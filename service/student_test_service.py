import logging
from core.event_log import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from fastapi import HTTPException, status
from typing import Dict, Any, List
from datetime import timedelta
from core.time_utils import utcnow
from helpers.tests.variant_helper import (
    answer_response, check_attempt, check_window, expire, issued, make_variant,
    public_questions, rules_for, selected_question, visible,
)
from schemas.tests.rules import AttemptRules
from helpers.tests.test_helper_service import (
    get_test_attempt_with_validation,
    validate_attempt_not_finished, validate_attempt_finished,
    get_test_attempt_by_id
)
from helpers.students.access_helper import check_course_enrollment
from helpers.students.progress_helper import update_course_progress_record
from models import (
    Test, Question, TestAttempt, QuestionAttempt,
    Material, Module, User, LessonProgress
)
from models.common import QuestionType
from AI.feedback import generate_feedback_for_attempt


def calculate_question_score(question: Question, selected_option_ids: List[int]) -> tuple[bool, float]:
    """
    Вычисление баллов за вопрос с частичным оцениванием.

    Возвращает:
        (is_fully_correct, partial_score)
        - is_fully_correct: bool - полностью правильный ответ
        - partial_score: float - частичный балл от 0.0 до 1.0
    """
    if question.type in (QuestionType.single, QuestionType.multiple):
        if (not isinstance(selected_option_ids, list)
                or any(type(value) is not int for value in selected_option_ids)
                or len(set(selected_option_ids)) != len(selected_option_ids)
                or not set(selected_option_ids).issubset({o.id for o in question.options})
                or (question.type == QuestionType.single and len(selected_option_ids) > 1)):
            raise HTTPException(422, 'Некорректный набор вариантов ответа')
    if question.type == QuestionType.single:
        correct_ids = {opt.id for opt in question.options if opt.is_correct}
        selected_ids = set(selected_option_ids)
        is_correct = correct_ids == selected_ids
        return is_correct, 1.0 if is_correct else 0.0

    elif question.type == QuestionType.multiple:
        correct_ids = {opt.id for opt in question.options if opt.is_correct}
        selected_ids = set(selected_option_ids)

        if correct_ids == selected_ids:
            return True, 1.0

        correct_selected = len(correct_ids & selected_ids)
        incorrect_selected = len(selected_ids - correct_ids)
        total_correct = len(correct_ids)
        if total_correct == 0:
            return False, 0.0

        # Формула: (правильные выборы / всего правильных) - штраф за неправильные
        # Штраф = (неправильные / всего правильных) * 0.5 (половина штрафа)
        score = (correct_selected / total_correct) - (incorrect_selected / total_correct * 0.5)
        score = max(0.0, score)
        return False, score
    else:
        return False, 0.0


async def mark_material_completed_on_test_pass(
    user_id: int, material_id: int,
    course_id: int, db: AsyncSession
):
    progress_result = await db.execute(
        select(LessonProgress).where(
            and_(
                LessonProgress.user_id == user_id,
                LessonProgress.lesson_id == material_id
            )
        )
    )
    existing_progress = progress_result.scalar_one_or_none()

    if not existing_progress:
        db.add(LessonProgress(user_id=user_id, lesson_id=material_id))
        await db.commit()

    await update_course_progress_record(user_id, course_id, db)


async def load_test(
    course_id: int, module_id: int,
    material_id: int, test_id: int,
    user: User, db: AsyncSession
):
    await check_course_enrollment(course_id, user, db)
    result = await db.execute(
        select(Test)
        .options(
            selectinload(Test.questions).selectinload(Question.options)
        )
        .with_for_update(of=Test)
        .join(Material)
        .join(Module)
        .where(
            and_(
                Test.id == test_id,
                Test.active.is_(True),
                Material.id == material_id,
                Module.id == module_id,
                Module.course_id == course_id,
                Test.status == "published"
            )
        )
    )
    test = result.scalar_one_or_none()
    if not test:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Test not found or not published"
        )

    return test


async def get_test_for_student(course_id, module_id, material_id, test_id, user, db):
    active = await db.scalar(select(TestAttempt).where(
        TestAttempt.test_id == test_id, TestAttempt.user_id == user.id,
        TestAttempt.finished_at.is_(None)).with_for_update())
    if active and active.variant:
        await check_attempt(active, course_id, module_id, material_id, user, db)
        variant = active.variant
        rules = rules_for(active)
        questions = issued(active)
        return dict(id=test_id, rules=rules, title=variant['title'], attempt_id=active.id,
                    deadline_at=active.deadline_at, num_questions=len(questions),
                    time_limit_seconds=variant['time_limit_seconds'], pass_threshold=variant['pass_threshold'],
                    questions=public_questions(questions, rules))

    test = await load_test(course_id, module_id, material_id, test_id, user, db)
    rules = AttemptRules() if active else AttemptRules.model_validate(test.rules)
    check_window(rules, utcnow())
    questions = test.questions
    # A preview must not reveal the pool or give extra time before starting.
    hidden = not active and (rules.sample_size or rules.shuffle_questions or rules.shuffle_options
                             or rules.max_attempts or test.time_limit_seconds or rules.closes_at)
    return dict(id=test.id, rules=rules, title=test.title,
                attempt_id=active.id if active else None, deadline_at=active.deadline_at if active else None,
                num_questions=rules.sample_size or len(questions),
                time_limit_seconds=test.time_limit_seconds,
                pass_threshold=test.pass_threshold,
                questions=[] if hidden else public_questions(questions, rules))


async def start_test_attempt(
    course_id: int, module_id: int,
    material_id: int, test_id: int,
    user: User, db: AsyncSession
):
    test = await load_test(
        course_id, module_id,
        material_id, test_id, user, db
    )
    active_attempt_result = await db.execute(
        select(TestAttempt).with_for_update().where(
            and_(
                TestAttempt.test_id == test_id,
                TestAttempt.user_id == user.id,
                TestAttempt.finished_at.is_(None)
            )
        )
    )
    active_attempt = active_attempt_result.scalar_one_or_none()
    if active_attempt and expire(active_attempt):
        await db.commit()
        return await start_test_attempt(course_id, module_id, material_id, test_id, user, db)
    if active_attempt:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You have an active test attempt. Please finish it first."
        )
    blocked_attempt_result = await db.execute(
        select(TestAttempt).where(
            and_(
                TestAttempt.test_id == test_id,
                TestAttempt.user_id == user.id,
                TestAttempt.blocked_until.isnot(None),
                TestAttempt.blocked_until > utcnow()
            )
        )
    )
    blocked_attempt = blocked_attempt_result.scalar_one_or_none()
    if blocked_attempt:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You are blocked from taking this test until {blocked_attempt.blocked_until}"
        )

    max_attempt_result = await db.execute(
        select(func.max(TestAttempt.attempt_number)).where(
            and_(
                TestAttempt.test_id == test_id,
                TestAttempt.user_id == user.id
            )
        )
    )
    max_attempt = max_attempt_result.scalar() or 0

    rules = AttemptRules.model_validate(test.rules)
    if rules.max_attempts and max_attempt >= rules.max_attempts:
        raise HTTPException(403, 'Попытки исчерпаны')
    now = utcnow()
    variant, deadline = make_variant(test, now)
    attempt = TestAttempt(
        variant=variant, deadline_at=deadline, started_at=now,
        test_id=test_id,
        user_id=user.id,
        attempt_number=max_attempt + 1
    )

    db.add(attempt)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You have an active test attempt. Please finish it first."
        )
    await db.refresh(attempt)

    return attempt


async def submit_answer(
    course_id: int, module_id: int,
    material_id: int, test_id: int,
    attempt_id: int, question_id: int,
    answer_data: Dict[str, Any],
    hint_used: bool, user: User,
    db: AsyncSession
):
    attempt = await get_test_attempt_with_validation(
        attempt_id, test_id, user, db, load_test=True, load_questions=True
    )

    await check_attempt(attempt, course_id, module_id, material_id, user, db)
    await validate_attempt_not_finished(attempt)

    question = selected_question(attempt, question_id)

    existing_attempt_result = await db.execute(
        select(QuestionAttempt).where(
            and_(
                QuestionAttempt.test_attempt_id == attempt_id,
                QuestionAttempt.question_id == question_id
            )
        )
    )
    existing_attempt = existing_attempt_result.scalar_one_or_none()
    if existing_attempt and existing_attempt.answer is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You have already answered this question"
        )

    is_fully_correct = False
    partial_score = 0.0
    if question.type in [QuestionType.single, QuestionType.multiple]:
        selected_ids = answer_data.get("selected_option_ids", [])
        is_fully_correct, partial_score = calculate_question_score(question, selected_ids)

    answer_data_with_score = answer_data.copy()
    answer_data_with_score["partial_score"] = partial_score

    if existing_attempt and existing_attempt.answer is None:
        existing_attempt.answer = answer_data_with_score
        existing_attempt.is_correct = is_fully_correct
        existing_attempt.hint_used = existing_attempt.hint_used or hint_used
        attempt.current_question_id = question_id

        await db.commit()
        await db.refresh(existing_attempt)

        return answer_response(existing_attempt, attempt)

    question_attempt = QuestionAttempt(
        test_attempt_id=attempt_id,
        question_id=question_id,
        answer=answer_data_with_score,
        is_correct=is_fully_correct,
        hint_used=hint_used,
        attempt_number=1
    )

    db.add(question_attempt)
    attempt.current_question_id = question_id

    await db.commit()
    await db.refresh(question_attempt)

    return answer_response(question_attempt, attempt)


async def finish_test_attempt(
    course_id: int, module_id: int,
    material_id: int, test_id: int,
    attempt_id: int, user: User,
    db: AsyncSession
):
    attempt = await get_test_attempt_with_validation(
        attempt_id, test_id, user, db,
        load_test=True, load_questions=True, load_answers=True
    )
    await check_attempt(attempt, course_id, module_id, material_id, user, db)
    await validate_attempt_not_finished(attempt)

    total_questions = len(issued(attempt))
    answer_attempts = [qa for qa in attempt.question_attempts if qa.answer is not None]
    answered_questions = len({qa.question_id for qa in answer_attempts})
    if answered_questions < total_questions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"You must answer all questions. Answered: {answered_questions}/{total_questions}"
        )

    total_score = 0.0
    for qa in answer_attempts:
        if isinstance(qa.answer, dict):
            partial_score = qa.answer.get("partial_score", 1.0 if qa.is_correct else 0.0)
        else:
            partial_score = 1.0 if qa.is_correct else 0.0
        total_score += partial_score

    return await complete_attempt(attempt, course_id, material_id, total_score, total_questions, db)


async def get_test_result(attempt_id: int, user: User, db: AsyncSession):
    attempt = await get_test_attempt_by_id(
        attempt_id, user, db,
        load_test=True, load_questions=True, load_answers=True
    )
    if expire(attempt):
        await db.commit()
    await validate_attempt_finished(attempt)
    rules = rules_for(attempt)
    show_errors = visible(rules.mistakes, rules)
    show_answers = visible(rules.correct_answers, rules)
    show_hints = visible(rules.hints, rules)

    answers_map = {qa.question_id: qa for qa in attempt.question_attempts}
    questions_results = []

    questions = issued(attempt)
    for question in questions:
        student_answer = answers_map.get(question.id)

        partial_score = 0.0
        if student_answer and student_answer.answer:
            partial_score = student_answer.answer.get("partial_score", 0.0)

        is_correct = bool(student_answer and student_answer.is_correct)
        answer = dict(student_answer.answer) if student_answer and student_answer.answer else None
        if answer and not show_errors:
            answer.pop('partial_score', None)

        question_result = {
            "question_id": question.id,
            "question_text": question.text,
            "options": [dict(id=o.id, content=o.content) for o in question.options],
            "student_answer": answer,
            "correct_option_ids": [o.id for o in question.options if o.is_correct] if show_answers else None,
            "is_correct": is_correct if show_errors else None,
            "hint_used": student_answer.hint_used if student_answer else False,
            "partial_score": round(partial_score * 100) if show_errors else None,
            "hint_text": question.hint_text if show_hints and (not show_errors or not is_correct) else None
        }
        questions_results.append(question_result)

    return {
        "attempt_id": attempt.id,
        "test_id": attempt.test_id,
        "test_title": attempt.variant['title'] if attempt.variant else attempt.test.title,
        "attempt_number": attempt.attempt_number,
        "started_at": attempt.started_at,
        "deadline_at": attempt.deadline_at,
        "finished_at": attempt.finished_at,
        "total_questions": len(questions),
        "score": attempt.score,
        "passed": attempt.passed,
        "questions_results": questions_results
    }


async def get_my_test_attempts(
    course_id: int, module_id: int,
    material_id: int, test_id: int,
    user: User, db: AsyncSession
):
    await check_course_enrollment(course_id, user, db)
    if not await db.scalar(select(Test.id).join(Material, Test.material_id == Material.id)
                           .join(Module, Material.module_id == Module.id).where(
                               Test.id == test_id, Material.id == material_id,
                               Module.id == module_id, Module.course_id == course_id)):
        raise HTTPException(404, 'Тест не найден в этом материале')
    result = await db.execute(
        select(TestAttempt)
        .options(selectinload(TestAttempt.test))
        .where(
            and_(
                TestAttempt.test_id == test_id,
                TestAttempt.user_id == user.id
            )
        )
        .order_by(TestAttempt.started_at.desc()).with_for_update()
    )
    attempts = result.scalars().all()

    if any(expire(item) for item in attempts if not item.finished_at):
        await db.commit()
    attempts_data = []
    for attempt in attempts:
        attempt_dict = {
            "id": attempt.id,
            "test_id": attempt.test_id,
            "test_title": attempt.variant['title'] if attempt.variant else attempt.test.title,
            "attempt_number": attempt.attempt_number,
            "started_at": attempt.started_at,
            "deadline_at": attempt.deadline_at,
            "finished_at": attempt.finished_at,
            "score": attempt.score,
            "passed": attempt.passed
        }
        attempts_data.append(attempt_dict)

    return attempts_data


async def submit_test_all_at_once(
    course_id: int, module_id: int,
    material_id: int, test_id: int,
    attempt_id: int, answers: List[Dict[str, Any]],
    user: User, db: AsyncSession,
    generate_feedback: bool = False
):
    attempt = await get_test_attempt_with_validation(
        attempt_id, test_id, user, db,
        load_test=True, load_questions=True
    )
    await check_attempt(attempt, course_id, module_id, material_id, user, db)
    await validate_attempt_not_finished(attempt)

    questions_map = {q.id: q for q in issued(attempt)}
    if len(answers) != len(questions_map) or {a['question_id'] for a in answers} != set(questions_map):
        raise HTTPException(400, 'Нужен ровно один ответ на каждый выданный вопрос')
    if await db.scalar(select(QuestionAttempt.id).where(QuestionAttempt.test_attempt_id == attempt.id).limit(1)):
        raise HTTPException(409, 'Уже сохранены отдельные ответы. Завершите попытку через finish')

    total_score = 0.0
    for answer_data in answers:
        question_id = answer_data["question_id"]
        question = questions_map[question_id]

        is_correct, partial_score = calculate_question_score(
            question,
            answer_data["answer"].get("selected_option_ids", [])
        )

        total_score += partial_score

        answer_with_score = answer_data["answer"].copy()
        answer_with_score["partial_score"] = partial_score

        question_attempt = QuestionAttempt(
            test_attempt_id=attempt_id,
            question_id=question_id,
            answer=answer_with_score,
            is_correct=is_correct,
            hint_used=answer_data.get("hint_used", False),
            attempt_number=1
        )
        db.add(question_attempt)

    return await complete_attempt(attempt, course_id, material_id, total_score, len(questions_map),
                                  db, generate_feedback)


async def complete_attempt(attempt, course_id, material_id, total_score, total_questions, db,
                           generate_feedback=False):
    score = round((total_score / total_questions * 100)) if total_questions > 0 else 0
    passed = score >= (attempt.variant['pass_threshold'] if attempt.variant else attempt.test.pass_threshold)

    attempt.finished_at = utcnow()
    attempt.score = score
    attempt.passed = passed

    consecutive_fails = 0
    if not passed:
        last_pass = await db.scalar(select(func.max(TestAttempt.attempt_number)).where(
            TestAttempt.test_id == attempt.test_id, TestAttempt.user_id == attempt.user_id,
            TestAttempt.passed.is_(True)))
        consecutive_fails = attempt.attempt_number - (last_pass or 0)
        if consecutive_fails >= 2:
            attempt.blocked_until = utcnow() + timedelta(minutes=5)

    await db.commit()
    await db.refresh(attempt)

    if passed:
        await mark_material_completed_on_test_pass(
            user_id=attempt.user_id, material_id=material_id,
            course_id=course_id, db=db
        )

    rules = rules_for(attempt)
    if passed:
        message = 'Тест успешно пройден'
    elif rules.max_attempts and attempt.attempt_number >= rules.max_attempts:
        message = 'Тест не пройден. Попытки исчерпаны'
    elif attempt.blocked_until:
        message = 'Следующая попытка будет доступна через пять минут'
    else:
        message = 'Тест не пройден'

    feedback_text = None
    allow_feedback = (visible(rules.mistakes, rules) and visible(rules.hints, rules)
                      and (rules.correct_answers == 'feedback_only' or visible(rules.correct_answers, rules)))
    if generate_feedback and allow_feedback:
        try:
            feedback = await generate_feedback_for_attempt(attempt, db)
            feedback_text = feedback.feedback_text
        except Exception as e:
            event('feedback.failed', level=logging.WARNING, error=e)

    return {
        "id": attempt.id,
        "test_id": attempt.test_id,
        "user_id": attempt.user_id,
        "score": attempt.score,
        "passed": attempt.passed,
        "attempt_number": attempt.attempt_number,
        "started_at": attempt.started_at,
        "deadline_at": attempt.deadline_at,
        "finished_at": attempt.finished_at,
        "blocked_until": attempt.blocked_until,
        "current_question_id": attempt.current_question_id,
        "blocked": attempt.blocked_until is not None,
        "consecutive_fails": consecutive_fails,
        "feedback_text": feedback_text,
        "message": message
    }


async def get_question_hint(
    course_id: int, module_id: int,
    material_id: int, test_id: int,
    attempt_id: int, question_id: int,
    user: User, db: AsyncSession
):
    attempt = await get_test_attempt_with_validation(
        attempt_id, test_id, user, db, load_test=True, load_questions=True
    )
    await check_attempt(attempt, course_id, module_id, material_id, user, db)
    await validate_attempt_not_finished(attempt)

    if rules_for(attempt).hints != 'immediate':
        raise HTTPException(403, 'Подсказки недоступны во время попытки')
    question = selected_question(attempt, question_id)

    if not question.hint_text:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This question does not have a hint"
        )

    existing_answer_result = await db.execute(
        select(QuestionAttempt).where(
            and_(
                QuestionAttempt.test_attempt_id == attempt_id,
                QuestionAttempt.question_id == question_id,
                QuestionAttempt.answer.isnot(None)
            )
        )
    )
    existing_answer = existing_answer_result.scalar_one_or_none()
    if existing_answer:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You have already answered this question"
        )

    return {
        "question_id": question.id,
        "hint_text": question.hint_text
    }


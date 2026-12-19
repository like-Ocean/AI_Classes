from datetime import timedelta
from random import SystemRandom

from fastapi import HTTPException
from sqlalchemy import select

from core.time_utils import utcnow
from helpers.students.access_helper import check_course_enrollment
from models import Material, Module, Test
from schemas.tests.rules import AttemptRules
from schemas.tests.tests import QuestionResponse

rng = SystemRandom()


def check_window(rules, now):
    if rules.opens_at and now < rules.opens_at:
        raise HTTPException(403, 'Тест ещё не открыт')
    if rules.closes_at and now >= rules.closes_at:
        raise HTTPException(403, 'Приём ответов завершён')


def make_variant(test, now):
    rules = AttemptRules.model_validate(test.rules)
    check_window(rules, now)
    pool = list(test.questions)
    if not pool or (rules.sample_size or 0) > len(pool):
        raise HTTPException(409, 'Недостаточно вопросов для начала теста')
    if rules.sample_size:
        pool = rng.sample(pool, rules.sample_size)
        pool.sort(key=lambda q: (q.position, q.id))
    if rules.shuffle_questions:
        rng.shuffle(pool)
    questions = []
    for index, question in enumerate(pool, 1):
        item = QuestionResponse.model_validate(question).model_dump(mode='json')
        if rules.shuffle_questions or rules.sample_size:
            item['position'] = index
        if rules.shuffle_options:
            rng.shuffle(item['options'])
        questions.append(item)
    deadline = rules.closes_at
    if test.time_limit_seconds:
        limit = now + timedelta(seconds=test.time_limit_seconds)
        deadline = min(limit, deadline) if deadline else limit
    return dict(questions=questions, title=test.title, pass_threshold=test.pass_threshold,
                time_limit_seconds=test.time_limit_seconds, rules=test.rules), deadline


def issued(attempt):
    if attempt.variant is None:
        return attempt.test.questions
    return [QuestionResponse.model_validate(q) for q in attempt.variant['questions']]


def rules_for(attempt):
    return AttemptRules.model_validate((attempt.variant or {}).get('rules', {}))


def visible(mode, rules, finished=True):
    return (mode == 'immediate' or
            (finished and mode == 'after_finish') or
            (finished and mode == 'after_close' and rules.closes_at is not None and utcnow() >= rules.closes_at))


def answer_response(row, attempt):
    if rules_for(attempt).mistakes == 'immediate':
        return row
    return dict(id=row.id, question_id=row.question_id, test_attempt_id=row.test_attempt_id,
                attempt_number=row.attempt_number, hint_used=row.hint_used, is_correct=None,
                answer={k: v for k, v in row.answer.items() if k != 'partial_score'})


def expire(attempt):
    if attempt.finished_at is None and attempt.deadline_at and utcnow() >= attempt.deadline_at:
        attempt.finished_at = attempt.deadline_at
        attempt.score = 0
        attempt.passed = False
        return True
    return False


async def check_attempt(attempt, course_id, module_id, material_id, user, db):
    await check_course_enrollment(course_id, user, db)
    # An already issued attempt can finish on the previous release of the same lesson.
    tests = Test.__table__
    target = await db.scalar(select(tests.c.id).join(Material, Material.id == tests.c.material_id)
        .join(Module, Module.id == Material.module_id).where(
            tests.c.id == attempt.test_id, tests.c.status == 'published',
            Material.id == material_id, Module.id == module_id, Module.course_id == course_id))
    if target is None:
        raise HTTPException(404, 'Тест не найден в этом материале')
    if expire(attempt):
        await db.commit()
        raise HTTPException(409, 'Время попытки истекло')


def selected_question(attempt, question_id):
    for q in issued(attempt):
        if q.id == question_id:
            return q
    raise HTTPException(404, 'Вопрос не входит в выданный вариант')


def public_questions(questions, rules):
    return [dict(id=q.id, text=q.text, position=q.position, type=q.type,
                 hint_text=q.hint_text if rules.hints == 'immediate' else None,
                 options=[dict(id=o.id, content=o.content) for o in q.options]) for q in questions]

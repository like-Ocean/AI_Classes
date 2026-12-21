from helpers.analytics.activity import record_generation
from AI import ai_service
from AI.response_schemas import validate_test
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from typing import List, Optional
from sqlalchemy.orm import selectinload
from fastapi import HTTPException, status
from models import Test, Question, AnswerOption, Material, User, Module
from models.common import QuestionType
from service.course_service import check_course_access
import logging

from core.event_log import event

AI_GENERATION_ATTEMPTS = 2
ALLOWED_QUESTION_TYPES = frozenset({"single", "multiple"})


def _validate_question_types(question_types: List[str]) -> None:
    if not isinstance(question_types, list) or not question_types:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="question_types must be a non-empty list of 'single' or 'multiple'"
        )
    invalid = sorted({str(t) for t in question_types if not isinstance(t, str) or t not in ALLOWED_QUESTION_TYPES})
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Unsupported question types: {', '.join(invalid)}. "
                "Allowed: single, multiple"
            )
        )


async def generate_test_with_ai(
    course_id: int, module_id: int,
    material_id: int, num_questions: int,
    question_types: List[str],
    pass_threshold: int, time_limit_minutes: int,
    user: User, db: AsyncSession,
    target_material_id: Optional[int] = None
):
    _validate_question_types(question_types)
    await check_course_access(course_id, user, db)
    result = await db.execute(
        select(Material)
        .join(Module)
        .where(
            and_(
                Material.id == material_id,
                Module.id == module_id,
                Module.course_id == course_id
            )
        )
    )
    source_material = result.scalar_one_or_none()
    if not source_material:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material not found in this module"
        )

    final_target_id = target_material_id if target_material_id is not None else material_id
    if target_material_id is not None and target_material_id != material_id:
        target_result = await db.execute(
            select(Material)
            .join(Module)
            .where(
                and_(
                    Material.id == target_material_id,
                    Module.id == module_id,
                    Module.course_id == course_id
                )
            )
        )
        if not target_result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target material not found in this module"
            )

    existing_test = await db.execute(
        select(Test).where(Test.material_id == final_target_id)
    )
    if existing_test.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Target material already has a test. Only one test per material is allowed."
        )
    material_content = ""
    if source_material.text_content:
        material_content = source_material.text_content
    elif source_material.transcript:
        material_content = source_material.transcript
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Source material must have text_content or transcript for test generation"
        )

    ai_response = None
    for attempt in range(1, AI_GENERATION_ATTEMPTS + 1):
        try:
            ai_response = await ai_service.generate_test(
                material_content=material_content,
                num_questions=num_questions,
                question_types=question_types
            )
            ai_response = validate_test(ai_response, num_questions, question_types)
            break
        except Exception as e:
            ai_response = None
            event('ai.test_attempt_failed', level=logging.WARNING, error=e, attempt=attempt)

    if ai_response is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI generation failed: service unavailable or invalid response. Try again later or create a test manually."
        )

    test = Test(
        title=ai_response.get("title", f"Тест по материалу: {source_material.title}"),
        num_questions=num_questions,
        time_limit_seconds=time_limit_minutes * 60 if time_limit_minutes else None,
        pass_threshold=pass_threshold,
        status="draft",
        generated_by_nn=True,
        created_by=user.id,
        module_id=module_id,
        material_id=final_target_id
    )

    db.add(test)
    await db.flush()

    for i, q_data in enumerate(ai_response.get("questions", []), 1):
        question = Question(
            test_id=test.id,
            text=q_data["text"],
            type=QuestionType(q_data["type"]),
            position=i,
            hint_text=q_data.get("hint_text")
        )

        db.add(question)
        await db.flush()

        for opt_data in q_data.get("options", []):
            option = AnswerOption(
                question_id=question.id,
                content=opt_data["content"],
                is_correct=opt_data["is_correct"]
            )
            db.add(option)

    record_generation(db, 'test')
    await db.commit()
    await db.refresh(test)

    result = await db.execute(
        select(Test)
        .options(
            selectinload(Test.questions).selectinload(Question.options)
        )
        .where(Test.id == test.id)
    )
    test_loaded = result.scalar_one()

    return test_loaded

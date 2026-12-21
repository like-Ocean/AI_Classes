from helpers.analytics.activity import record_generation
from fastapi import HTTPException
from sqlalchemy import select, text

from AI import ai_service
from AI.response_schemas import validate_test
from AI.test_generation import AI_GENERATION_ATTEMPTS
from helpers.question_bank.bank_helper import assign, draft_material, lookup, serialize
from models import Module, Test
from models.tests import BankQuestion
from schemas.course_versions.versions import DraftSave, TestSettings
from schemas.question_bank.questions import BankInput
from service.course_service import check_course_access
from service.course_version_service import save


async def list_questions(course_id, user, db, category, difficulty, offset, limit):
    await check_course_access(course_id, user, db, allow_admin=True)
    query = select(BankQuestion).where(BankQuestion.course_id == course_id)
    if category:
        query = query.where(BankQuestion.category == category)
    if difficulty:
        query = query.where(BankQuestion.difficulty == difficulty)
    rows = await db.scalars(query.order_by(BankQuestion.id).offset(offset).limit(limit))
    return [serialize(row) for row in rows]


async def write(course_id, data, user, db, question_id=None):
    await check_course_access(course_id, user, db, allow_admin=True)
    if question_id is None:
        row = BankQuestion(course_id=course_id, generated_by_nn=False)
    else:
        row, = await lookup(db, course_id, [question_id])
    db.add(assign(row, data))
    await db.commit()
    return serialize(row)


async def remove(course_id, question_id, user, db):
    await check_course_access(course_id, user, db, allow_admin=True)
    row, = await lookup(db, course_id, [question_id])
    await db.delete(row)
    await db.commit()


async def generate(course_id, data, user, db):
    _, material = await draft_material(course_id, data, user, db)
    source = material.text_content or material.transcript
    if not source or not source.strip():
        raise HTTPException(422, 'Для генерации нужен текст или расшифровка')
    await db.commit()
    for _ in range(AI_GENERATION_ATTEMPTS):
        try:
            raw = await ai_service.generate_test(
                material_content=source, num_questions=data.num_questions,
                question_types=data.question_types
            )
            valid = validate_test(raw, data.num_questions, data.question_types)
            questions = [
                BankInput(category=data.category, difficulty=data.difficulty, **q)
                for q in valid['questions']
            ]
            break
        except Exception:
            continue
    else:
        raise HTTPException(502, 'Не удалось сгенерировать вопросы')
    await draft_material(course_id, data, user, db)
    items = [assign(BankQuestion(course_id=course_id, generated_by_nn=True), q) for q in questions]
    record_generation(db, 'bank')
    db.add_all(items)
    await db.commit()
    return [serialize(row) for row in items]


async def build(course_id, data, user, db):
    content, material = await draft_material(course_id, data, user, db)
    items = await lookup(db, course_id, data.question_ids)
    questions = [dict(position=i, **row.content) for i, row in enumerate(items, 1)]
    material.tests.append(TestSettings(
        title=data.title, num_questions=len(items), pass_threshold=data.pass_threshold,
        time_limit_seconds=data.time_limit_seconds, rules=data.rules, questions=questions,
        generated_by_nn=any(row.generated_by_nn for row in items)))
    return await save(course_id, DraftSave(expected_revision=data.expected_revision, content=content), user, db)


async def analytics(course_id, test_id, user, db):
    await check_course_access(course_id, user, db, allow_admin=True)
    db.info['release_read_all'] = True
    test = await db.scalar(select(Test).join(Module, Test.module_id == Module.id).where(
        Module.course_id == course_id, Test.id == test_id))
    if test is None:
        raise HTTPException(404, 'Тест не найден')
    result = await db.execute(text("""
        WITH finished AS (
            SELECT id, variant, coalesce(score,0) AS score, coalesce(passed,false) AS passed
            FROM test_attempts WHERE test_id=:tid AND (finished_at IS NOT NULL OR deadline_at <= now())
        ), issued AS (
            SELECT f.id, (q->>'id')::int AS question_id, q->>'text' AS label
            FROM finished f CROSS JOIN LATERAL jsonb_array_elements(f.variant->'questions') q
            UNION ALL
            SELECT f.id, q.id, q.text FROM finished f
            JOIN question_attempts a ON a.test_attempt_id=f.id
            JOIN questions q ON q.id=a.question_id WHERE f.variant IS NULL
        ), stats AS (
            SELECT i.question_id, i.label AS text, count(*) AS shown,
                   count(*) FILTER (WHERE a.is_correct) AS correct,
                   round(100 * avg(coalesce(a.is_correct,false)::int),2) AS success_percent
            FROM issued i LEFT JOIN question_attempts a
              ON a.test_attempt_id=i.id AND a.question_id=i.question_id
            GROUP BY i.question_id, i.label
        )
        SELECT count(*) AS completed, round(avg(score),2) AS average_score,
               round(100 * avg(passed::int),2) AS pass_percent,
               coalesce((SELECT jsonb_agg(stats ORDER BY success_percent, shown DESC, question_id, text)
                         FROM stats), '[]'::jsonb) AS hardest_questions
        FROM finished
    """), {'tid': test_id})
    return result.mappings().one()

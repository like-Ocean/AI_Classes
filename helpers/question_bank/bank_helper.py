from fastapi import HTTPException
from sqlalchemy import select

from models.tests import BankQuestion
from schemas.course_versions.versions import CourseSnapshot
from service.course_version_service import read


def serialize(row):
    return dict(id=row.id, category=row.category, difficulty=row.difficulty,
                generated_by_nn=row.generated_by_nn, **row.content)


def assign(row, data):
    row.category = data.category
    row.difficulty = data.difficulty
    row.content = data.model_dump(exclude={'category', 'difficulty'})
    return row


async def lookup(db, course_id, ids):
    rows = await db.scalars(select(BankQuestion).where(
        BankQuestion.course_id == course_id, BankQuestion.id.in_(ids)))
    items = {row.id: row for row in rows}
    if len(items) != len(ids):
        raise HTTPException(404, 'Вопрос не найден в банке курса')
    return [items[key] for key in ids]


async def draft_material(course_id, data, user, db):
    state = await read(course_id, user, db)
    if data.expected_revision != state['revision']:
        raise HTTPException(409, 'Черновик изменился. Обновите страницу')
    content = CourseSnapshot.model_validate(state['content'])
    for module in content.modules:
        if module.position == data.module_position:
            for material in module.materials:
                if material.position == data.material_position:
                    return content, material
    raise HTTPException(404, 'Материал не найден в черновике')

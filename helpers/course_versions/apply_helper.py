import asyncio
from pathlib import Path
from fastapi import HTTPException
from sqlalchemy import delete, select, update
from models import (
    AnswerOption, CourseTheme, File, HomeworkAssignment, Material, MaterialFile,
    Module, Question
)
from models import Test as DBTest
from schemas.course_versions.versions import HomeworkDraft, TestSettings
from helpers.course_versions.snapshot_helper import snapshot_test
from service.file_access_service import require_file_attachment_access
from helpers.course_theme.logo_helper import verify_logo


async def validate_snapshot(course, content, user, db, *, publishing=False):
    if publishing and (not content.modules or not any(module.materials for module in content.modules)):
        raise HTTPException(422, 'Publication requires learning materials')
    if publishing and (not content.title.strip() or any(not module.title.strip() or
        any(not material.title.strip() for material in module.materials) for module in content.modules)):
        raise HTTPException(422, 'Course, module and material titles must contain text')
    file_ids = set()
    for module in content.modules:
        stored = await db.get(Module, module.id) if module.id else None
        if module.id and (stored is None or stored.course_id != course.id):
            raise HTTPException(422, 'Module does not belong to this course')
        for material in module.materials:
            stored = await db.get(Material, material.id) if material.id else None
            if material.id and (stored is None or stored.module_id != module.id):
                raise HTTPException(422, 'Material does not belong to this module')
            file_ids.update(material.file_ids)
            if len(set(material.file_ids)) != len(material.file_ids):
                raise HTTPException(422, 'Duplicate material files')
            if publishing and not (material.text_content or material.transcript or material.content_url or material.file_ids):
                raise HTTPException(422, 'A material requires content')
            for model, items in ((DBTest, material.tests), (HomeworkAssignment, material.homework)):
                for item in items:
                    stored = await db.get(model, item.id) if item.id else None
                    if item.id and (stored is None or stored.material_id != material.id):
                        raise HTTPException(422, 'Assessment does not belong to this material')
            if publishing:
                for test in material.tests:
                    if (test.rules.sample_size or 0) > len(test.questions):
                        raise HTTPException(422, 'Недостаточно вопросов для случайной выборки')
                    if test.status != 'published':
                        raise HTTPException(422, 'Review all included tests before publication')
                    if len(test.questions) != test.num_questions or len({q.position for q in test.questions}) != len(test.questions):
                        raise HTTPException(422, 'Published test questions are incomplete')
                    for question in test.questions:
                        count = sum(option.is_correct for option in question.options)
                        if question.type.value != 'text' and (len(question.options) < 2 or count == 0):
                            raise HTTPException(422, 'Question requires answer choices and a correct answer')
                        if question.type.value == 'single' and count != 1:
                            raise HTTPException(422, 'Single choice requires one correct answer')
    if content.theme and content.theme.logo_file_id:
        file_ids.add(content.theme.logo_file_id)
    for file_id in sorted(file_ids):
        file = await db.scalar(select(File).where(File.id == file_id).with_for_update())
        if file is None:
            raise HTTPException(422, 'A referenced file is unavailable')
        await require_file_attachment_access(file, user, db)
        path = Path(file.file_path)
        if publishing and (not path.is_file() or path.stat().st_size != file.file_size):
            raise HTTPException(422, 'A referenced file is missing or incomplete')
        if publishing and content.theme and content.theme.logo_file_id == file_id:
            await asyncio.to_thread(verify_logo, str(path))
    return file_ids


async def apply_test(data, material, module, user, db):
    old = await db.get(DBTest, data.id) if data.id else None
    if old:
        before = TestSettings.model_validate(await snapshot_test(old, db)).model_dump(mode='json')
        if before == data.model_dump(mode='json'):
            old.active = True
            return
    values = data.model_dump(exclude={'id', 'questions'})
    values['rules'] = data.rules.model_dump(mode='json')
    test = DBTest(**values, material_id=material.id, module_id=module.id, created_by=user.id, active=True)
    db.add(test)
    await db.flush()
    for question in data.questions:
        row = Question(test_id=test.id, **question.model_dump(exclude={'id', 'options'}))
        db.add(row)
        await db.flush()
        for option in question.options:
            db.add(AnswerOption(question_id=row.id, **option.model_dump(exclude={'id'})))


async def apply_homework(data, material, module, course, user, db):
    old = await db.get(HomeworkAssignment, data.id) if data.id else None
    if old:
        before = HomeworkDraft.model_validate({key: getattr(old, key) for key in
            ('id', 'description', 'allowed_formats', 'deadline', 'code_config')})
        if before.model_dump(mode='json') == data.model_dump(mode='json'):
            old.active = True
            return
    db.add(HomeworkAssignment(
        course_id=course.id, module_id=module.id, material_id=material.id,
        created_by=user.id, active=True, **data.model_dump(exclude={'id'})
        )
    )


async def lock_content(course, db):
    modules = (await db.scalars(
        select(Module).where(Module.course_id == course.id).order_by(Module.id)
        .with_for_update()
    )).all()
    module_ids = [row.id for row in modules]
    materials = (await db.scalars(
        select(Material).where(Material.module_id.in_(module_ids))
        .order_by(Material.id).with_for_update()
    )).all()
    tests = (await db.scalars(
        select(DBTest).where(DBTest.module_id.in_(module_ids))
        .order_by(DBTest.id).with_for_update()
    )).all()
    return modules, materials, tests


async def apply_content(course, content, user, db, locked):
    modules, materials, tests = locked
    for row in [*modules, *materials, *tests]:
        row.active = False
    await db.execute(update(HomeworkAssignment).where(HomeworkAssignment.course_id == course.id).values(active=False))
    await db.flush()
    for key in ('title', 'description', 'img_url'):
        setattr(course, key, getattr(content, key))
    for module_data in content.modules:
        module = await db.get(Module, module_data.id) if module_data.id else Module(course_id=course.id)
        module.title, module.position, module.active = module_data.title, module_data.position, True
        db.add(module)
        await db.flush()
        for material_data in module_data.materials:
            material = await db.get(Material, material_data.id) if material_data.id else Material(module_id=module.id)
            for key, value in material_data.model_dump(exclude={'id', 'tests', 'file_ids', 'homework'}).items():
                setattr(material, key, value)
            material.active = True
            db.add(material)
            await db.flush()
            await db.execute(delete(MaterialFile).where(MaterialFile.material_id == material.id))
            for file_id in material_data.file_ids:
                db.add(MaterialFile(material_id=material.id, file_id=file_id))
            for data in material_data.tests:
                await apply_test(data, material, module, user, db)
            for data in material_data.homework:
                await apply_homework(data, material, module, course, user, db)
    await db.execute(delete(CourseTheme).where(CourseTheme.course_id == course.id))
    if content.theme:
        media_type = None
        if content.theme.logo_file_id:
            file = await db.get(File, content.theme.logo_file_id)
            media_type = await asyncio.to_thread(verify_logo, file.file_path)
        db.add(CourseTheme(
            course_id=course.id,
            updated_by=user.id,
            logo_media_type=media_type,
            **content.theme.model_dump()
        ))
    await db.flush()

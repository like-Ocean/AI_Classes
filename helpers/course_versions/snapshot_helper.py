from sqlalchemy import select
from models import CourseTheme, Material, MaterialFile, Module, Question, AnswerOption, HomeworkAssignment
from models import Test as DBTest
from schemas.course_versions.versions import CourseSnapshot


async def snapshot(course, db):
    modules = (await db.scalars(
        select(Module).where(
            Module.course_id == course.id, Module.active).order_by(Module.position, Module.id)
        )
    ).all()
    content = {'title': course.title, 'description': course.description, 'img_url': course.img_url, 'modules': []}
    for module in modules:
        item = {'id': module.id, 'title': module.title, 'position': module.position, 'materials': []}
        materials = (await db.scalars(
            select(Material).where(
                Material.module_id == module.id, Material.active
            ).order_by(Material.position, Material.id))).all()
        for material in materials:
            data = {key: getattr(material, key) for key in
                    ('id', 'title', 'type', 'content_url', 'text_content', 'transcript', 'position')}
            data['file_ids'] = list((await db.scalars(select(MaterialFile.file_id)
                .where(MaterialFile.material_id == material.id).order_by(MaterialFile.id))).all())
            tests = (await db.scalars(
                select(DBTest).where(DBTest.material_id == material.id, DBTest.active).order_by(DBTest.id)
            )).all()
            data['tests'] = [await snapshot_test(test, db) for test in tests]
            homework = (await db.scalars(select(HomeworkAssignment).where(
                HomeworkAssignment.material_id == material.id, HomeworkAssignment.active).order_by(HomeworkAssignment.id))).all()
            data['homework'] = [{key: getattr(item, key) for key in
                ('id', 'description', 'allowed_formats', 'deadline', 'code_config')} for item in homework]
            item['materials'].append(data)
        content['modules'].append(item)
    theme = await db.get(CourseTheme, course.id)
    if theme:
        content['theme'] = {
            'schema_version': theme.schema_version, 
            'palette': theme.palette,
            'logo_file_id': theme.logo_file_id
        }
    return CourseSnapshot.model_validate(content).model_dump(mode='json')


async def snapshot_test(test, db):
    data = {key: getattr(test, key) for key in
        ('id', 'title', 'num_questions', 'time_limit_seconds', 'pass_threshold', 'status', 'generated_by_nn', 'rules')}
    questions = (await db.scalars(
        select(Question).where(Question.test_id == test.id).order_by(Question.position, Question.id)
    )).all()
    data['questions'] = []
    for question in questions:
        item = {key: getattr(question, key) for key in ('id', 'text', 'type', 'position', 'hint_text')}
        options = (await db.scalars(
            select(AnswerOption).where(AnswerOption.question_id == question.id).order_by(AnswerOption.id)
        )).all()
        item['options'] = [{key: getattr(option, key) for key in ('id', 'content', 'is_correct')} for option in options]
        data['questions'].append(item)
    return data

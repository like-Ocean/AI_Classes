from helpers.analytics.activity import record_generation
from pathlib import Path
from helpers.documents.document_helper import EXTENSIONS
from service.document_service import enqueue_document
from helpers.subscriptions.entitlement_helper import require_feature
import json
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from models import (
    File, Course, CourseDraft, CourseVersion, 
    CourseDraftFile, CourseVersionFile, CourseProgress, LessonProgress, Material, Module, User
)
from schemas.course_versions.versions import CourseSnapshot
from helpers.course_versions.apply_helper import apply_content, lock_content, validate_snapshot
from helpers.course_versions.snapshot_helper import snapshot
from service.course_service import check_course_access


async def locked_course(course_id, user, db):
    await check_course_access(course_id, user, db, allow_admin=True)
    db.info['release_read_all'] = True
    return await db.scalar(select(Course).where(Course.id == course_id).with_for_update().execution_options(populate_existing=True))


async def draft_for(course, db):
    draft = await db.get(CourseDraft, course.id, with_for_update=True)
    if draft is None:
        raise HTTPException(404, 'Open a course draft first')
    return draft


def check_revision(draft, expected):
    if draft.revision != expected:
        raise HTTPException(409, 'The draft changed; reload before saving or publishing')


async def writable(db):
    await db.execute(text("SELECT set_config('lotos.publish_write','on',true)"))


async def pin_files(db, model, key, value, files, tenant_id):
    await db.execute(delete(model).where(getattr(model, key) == value))
    for file_id in sorted(files):
        db.add(model(**{key: value, 'file_id': file_id, 'tenant_id': tenant_id}))


async def theme_entitlement(course, content, db):
    current = await snapshot(course, db)
    if content.model_dump(mode='json')['theme'] != current['theme']:
        await require_feature(db, 'theme_versions', tenant_id=course.tenant_id)


async def begin(course_id, user, db):
    course = await locked_course(course_id, user, db)
    draft = await db.get(CourseDraft, course.id)
    if draft is None:
        content = await snapshot(course, db)
        if not course.versioned:
            await writable(db)
            version = CourseVersion(
                course_id=course.id, number=1, content=content,
                message='Adopt existing course', tenant_id=course.tenant_id
            )
            db.add(version)
            await db.flush()
            files = await validate_snapshot(course, CourseSnapshot.model_validate(content), user, db)
            await pin_files(db, CourseVersionFile, 'version_id', version.id, files, course.tenant_id)
            course.versioned, course.published_number = True, 1
        draft = CourseDraft(course_id=course.id, content=content, revision=1, updated_by=user.id)
        db.add(draft)
        await db.flush()
        files = await validate_snapshot(course, CourseSnapshot.model_validate(content), user, db)
        await pin_files(db, CourseDraftFile, 'course_id', course.id, files, course.tenant_id)
        await db.commit()
    return {'course_id': course.id, 'revision': draft.revision, 'content': draft.content}


async def save(course_id, data, user, db):
    course = await locked_course(course_id, user, db)
    draft = await draft_for(course, db)
    check_revision(draft, data.expected_revision)
    if len(json.dumps(data.content.model_dump(mode='json'), ensure_ascii=False).encode()) > 4 * 1024 ** 2:
        raise HTTPException(413, 'Course snapshot exceeds 4 MiB')
    await theme_entitlement(course, data.content, db)
    files = await validate_snapshot(course, data.content, user, db)
    attachments = {
        fid for module in data.content.modules for material in module.materials
        for fid in material.file_ids
    }
    if attachments:
        previous = set(await db.scalars(select(CourseDraftFile.file_id).where(CourseDraftFile.course_id == course.id)))
        for file in await db.scalars(select(File).where(File.id.in_(attachments - previous)).order_by(File.id)):
            if Path(file.original_filename).suffix.lower() in EXTENSIONS:
                await enqueue_document(file.id, user, db, commit=False)
    draft.content, draft.updated_by = data.content.model_dump(mode='json'), user.id
    draft.revision += 1
    await pin_files(db, CourseDraftFile, 'course_id', course.id, files, course.tenant_id)
    await db.commit()
    return {'course_id': course.id, 'revision': draft.revision, 'content': draft.content}


async def publish(course_id, data, user, db, *, restore=None):
    course = await locked_course(course_id, user, db)
    draft = await draft_for(course, db)
    check_revision(draft, data.expected_revision)
    if restore is None:
        content = CourseSnapshot.model_validate(draft.content)
    else:
        version = await db.scalar(
            select(CourseVersion).where(
                CourseVersion.id == restore, CourseVersion.course_id == course.id
            )
        )
                                                              
        if version is None:
            raise HTTPException(404, 'Course version not found')
        content = CourseSnapshot.model_validate(version.content)
    await theme_entitlement(course, content, db)
    locked = await lock_content(course, db)
    files = await validate_snapshot(course, content, user, db, publishing=True)
    await writable(db)
    await apply_content(course, content, user, db, locked)
    total = select(func.count(Material.id)).join(Module).where(
        Module.course_id == course.id, Module.active, Material.active).scalar_subquery()
    completed = select(func.count(LessonProgress.id)).join(Material, LessonProgress.lesson_id == Material.id).join(Module).where(
        Module.course_id == course.id, Module.active, Material.active,
        LessonProgress.user_id == CourseProgress.user_id).correlate(CourseProgress).scalar_subquery()
    await db.execute(update(CourseProgress).where(CourseProgress.course_id == course.id,
        CourseProgress.user_id.in_(select(User.id))).values(total_items=total, completed_items=completed))
    current = await snapshot(course, db)
    number = (await db.scalar(select(func.max(CourseVersion.number)).where(CourseVersion.course_id == course.id)) or 0) + 1
    version = CourseVersion(
        course_id=course.id, number=number, content=current, published_by=user.id,
        message=data.message, restored_from=restore, tenant_id=course.tenant_id
    )
    db.add(version)
    await db.flush()
    await pin_files(db, CourseVersionFile, 'version_id', version.id, files, course.tenant_id)
    await pin_files(db, CourseDraftFile, 'course_id', course.id, files, course.tenant_id)
    course.published_number, course.versioned = number, True
    draft.content, draft.updated_by = current, user.id
    draft.revision += 1
    await db.commit()
    return version


async def history(course_id, user, db):
    await check_course_access(course_id, user, db, allow_admin=True)
    return list((await db.scalars(
        select(CourseVersion).where(CourseVersion.course_id == course_id)
        .order_by(CourseVersion.number.desc())
    )).all())


async def preview(course_id, version_id, user, db):
    await check_course_access(course_id, user, db, allow_admin=True)
    version = await db.scalar(
        select(CourseVersion).where(
            CourseVersion.id == version_id, CourseVersion.course_id == course_id)
        )
    if version is None:
        raise HTTPException(404, 'Course version not found')
    return version.content


async def create(data, user, db):
    from service.course_service import create_course
    course = await create_course(data, user, db)
    draft = await db.get(CourseDraft, course.id)
    return {'course_id': course.id, 'revision': draft.revision, 'content': draft.content}


async def read(course_id, user, db):
    course = await locked_course(course_id, user, db)
    draft = await draft_for(course, db)
    return {'course_id': course.id, 'revision': draft.revision, 'content': draft.content}


async def generate_test(course_id, data, user, db):
    from AI import ai_service
    from AI.response_schemas import validate_test
    from AI.test_generation import AI_GENERATION_ATTEMPTS, _validate_question_types
    from schemas.course_versions.versions import DraftSave, TestSettings
    _validate_question_types(data.question_types)
    if data.target_material_id is not None:
        raise HTTPException(422, 'Choose the target by its position in the draft')
    state = await read(course_id, user, db)
    if state['revision'] != data.expected_revision:
        raise HTTPException(409, 'The draft changed; reload before generation')
    content = CourseSnapshot.model_validate(state['content'])
    module = next((item for item in content.modules if item.position == data.module_position), None)
    material = next((item for item in module.materials if item.position == data.material_position), None) if module else None
    if material is None:
        raise HTTPException(404, 'Draft material not found')
    source = material.text_content or material.transcript
    if not source:
        raise HTTPException(422, 'Draft material requires text or a transcript')
    await db.commit()
    generated = None
    for _ in range(AI_GENERATION_ATTEMPTS):
        try:
            generated = validate_test(await ai_service.generate_test(
                material_content=source, num_questions=data.num_questions,
                question_types=data.question_types), data.num_questions, data.question_types)
            break
        except Exception:
            generated = None
    if generated is None:
        raise HTTPException(502, 'AI generation failed or returned invalid data')
    questions = [{**question, 'position': index} for index, question in enumerate(generated['questions'], 1)]
    material.tests.append(TestSettings(title=generated['title'], num_questions=data.num_questions,
        time_limit_seconds=data.time_limit_minutes * 60, pass_threshold=data.pass_threshold,
        status='draft', generated_by_nn=True, questions=questions))
    record_generation(db, 'test')
    return await save(course_id, DraftSave(expected_revision=data.expected_revision, content=content), user, db)


async def restore_theme(course_id, version_id, data, user, db):
    from copy import deepcopy
    from schemas.course_versions.versions import DraftSave
    state = await read(course_id, user, db)
    if state['revision'] != data.expected_revision:
        raise HTTPException(409, 'The draft changed; reload before restoring a theme')
    version = await db.scalar(select(CourseVersion).where(
        CourseVersion.id == version_id, CourseVersion.course_id == course_id))
    if version is None:
        raise HTTPException(404, 'Course version not found')
    await require_feature(db, 'theme_versions')
    content = deepcopy(state['content'])
    content['theme'] = version.content.get('theme')
    return await save(course_id, DraftSave(
        expected_revision=data.expected_revision,
        content=CourseSnapshot.model_validate(content)
    ), user, db)

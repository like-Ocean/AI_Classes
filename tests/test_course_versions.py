import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from models import (Course, CourseDraft, CourseVersion, File, HomeworkAssignment, HomeworkSubmission,
                    JournalGrade, LessonProgress, Material, Module, TestAttempt as AttemptRecord)
from models import Test as DBTest
from service.file_service import delete_file


async def open_draft(client, teacher, course_id):
    response = await client.post(f'/api/courses/{course_id}/draft', headers=teacher.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def save(client, teacher, course_id, draft):
    return await client.put(f'/api/courses/{course_id}/draft', headers=teacher.headers,
                            json={'expected_revision': draft['revision'], 'content': draft['content']})


async def publish(client, admin, course_id, revision):
    return await client.post(f'/api/courses/{course_id}/versions/publish', headers=admin.headers,
                             json={'expected_revision': revision, 'message': 'Reviewed'})


def lesson(title='Lesson', text='Published content'):
    return {'title': title, 'position': 1, 'materials': [
        {'title': 'Material', 'position': 1, 'type': 'text', 'text_content': text}]}


async def test_draft_is_hidden_and_only_admin_publishes(client, create_user):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    created = await client.post('/api/course-drafts', headers=teacher.headers, json={'title': 'Private draft'})
    assert created.status_code == 201, created.text
    draft = created.json()
    cid = draft['course_id']
    assert (await client.get(f'/api/public/courses/{cid}')).status_code == 404
    assert cid not in [course['id'] for course in (await client.get('/api/public/courses')).json()['courses']]
    assert (await publish(client, admin, cid, 1)).status_code == 422
    draft['content']['modules'] = [lesson()]
    saved = await save(client, teacher, cid, draft)
    assert saved.status_code == 200, saved.text
    revision = saved.json()['revision']
    assert (await publish(client, teacher, cid, revision)).status_code == 403
    released = await publish(client, admin, cid, revision)
    assert released.status_code == 201, released.text
    assert released.json()['number'] == 1
    assert (await client.get(f'/api/public/courses/{cid}')).json()['title'] == 'Private draft'


async def test_students_see_publication_and_restore_preserves_progress(client, create_user, create_course_with_material,
                                                                     enroll_student, session_factory):
    teacher, student, admin = await create_user('teacher'), await create_user('student'), await create_user('admin')
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    before = (await client.get(course.material_path, headers=student.headers)).json()
    async with session_factory() as db:
        progress = LessonProgress(user_id=student.id, lesson_id=course.material_id)
        grade = JournalGrade(course_id=course.course_id, student_id=student.id, value=91)
        db.add_all([progress, grade])
        await db.commit()
    draft = await open_draft(client, teacher, course.course_id)
    initial = (await client.get(f'/api/courses/{course.course_id}/versions', headers=teacher.headers)).json()[0]
    draft['content']['title'] = 'Revised title'
    draft['content']['modules'][0]['materials'][0]['text_content'] = 'New chapter text'
    draft['content']['theme'] = {'palette': {'primary': '#000000', 'background': '#FFFFFF', 'accent': '#111111'}}
    saved = await save(client, teacher, course.course_id, draft)
    assert saved.status_code == 200, saved.text
    assert (await client.get(course.material_path, headers=student.headers)).json()['text_content'] == before['text_content']
    released = await publish(client, admin, course.course_id, saved.json()['revision'])
    assert released.status_code == 201, released.text
    assert (await client.get(course.material_path, headers=student.headers)).json()['text_content'] == 'New chapter text'
    direct = await client.put(f'/api/teacher/courses/{course.course_id}', headers=teacher.headers, json={'title': 'Bypass'})
    assert direct.status_code == 409, direct.text
    current = await open_draft(client, teacher, course.course_id)
    restored = await client.post(f"/api/courses/{course.course_id}/versions/{initial['id']}/restore",
        headers=admin.headers, json={'expected_revision': current['revision']})
    assert restored.status_code == 201, restored.text
    assert restored.json()['number'] == 3 and restored.json()['restored_from'] == initial['id']
    assert (await client.get(course.material_path, headers=student.headers)).json()['text_content'] == before['text_content']
    assert (await client.get(f'/api/courses/{course.course_id}/theme')).json()['is_default']
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(LessonProgress)) == 1
        assert (await db.scalar(select(JournalGrade))).value == 91


async def test_concurrent_save_and_publication_require_current_revision(client, create_user, create_course_with_material):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    course = await create_course_with_material(teacher)
    draft = await open_draft(client, teacher, course.course_id)
    changed = deepcopy(draft)
    changed['content']['title'] = 'Concurrent'
    saves = await asyncio.gather(save(client, teacher, course.course_id, draft), save(client, teacher, course.course_id, changed))
    assert sorted(response.status_code for response in saves) == [200, 409]
    revision = next(response.json()['revision'] for response in saves if response.status_code == 200)
    releases = await asyncio.gather(publish(client, admin, course.course_id, revision),
                                    publish(client, admin, course.course_id, revision))
    assert sorted(response.status_code for response in releases) == [201, 409]
    assert len((await client.get(f'/api/courses/{course.course_id}/versions', headers=teacher.headers)).json()) == 2


async def test_snapshot_files_stay_pinned_even_when_removed_from_live_course(client, create_user, create_course_with_material,
                                                                           session_factory, enroll_student):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    student, stranger = await create_user('student'), await create_user('student')
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    file = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                             files={'file': ('source.txt', b'source', 'text/plain')})
    fid = file.json()['id']
    draft = await open_draft(client, teacher, course.course_id)
    draft['content']['modules'][0]['materials'][0]['file_ids'] = [fid]
    saved = (await save(client, teacher, course.course_id, draft)).json()
    assert (await client.get(f'/api/files/{fid}/download', headers=student.headers)).status_code == 403
    assert (await publish(client, admin, course.course_id, saved['revision'])).status_code == 201
    saved = await open_draft(client, teacher, course.course_id)
    saved['content']['modules'][0]['materials'][0]['file_ids'] = []
    saved = (await save(client, teacher, course.course_id, saved)).json()
    assert (await publish(client, admin, course.course_id, saved['revision'])).status_code == 201
    async with session_factory() as db:
        with pytest.raises(HTTPException):
            await delete_file(fid, db)
        assert Path((await db.get(File, fid)).file_path).is_file()
    assert (await client.get(f'/api/files/{fid}/download', headers=student.headers)).content == b'source'
    assert (await client.get(f'/api/files/{fid}/download', headers=stranger.headers)).status_code == 403


async def test_versions_and_drafts_are_isolated_between_domains(client, create_user, create_course_with_material):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    course = await create_course_with_material(teacher)
    draft = await open_draft(client, teacher, course.course_id)
    version = (await client.get(f'/api/courses/{course.course_id}/versions', headers=teacher.headers)).json()[0]
    other = await client.post('/api/admin/tenants', headers=admin.headers, json={'name': 'Other', 'hostname': 'other.example'})
    other_id = other.json()['id']
    assert (await client.put(f'/api/admin/tenants/{other_id}/members/{teacher.id}', headers=admin.headers,
                             json={'role': 'teacher'})).status_code == 200
    headers = {**teacher.headers, 'Host': 'other.example'}
    for path in (f'/api/courses/{course.course_id}/draft', f"/api/courses/{course.course_id}/versions/{version['id']}"):
        assert (await client.get(path, headers=headers)).status_code == 404
    bad = deepcopy(draft)
    bad['content']['modules'][0]['id'] = 999999
    assert (await save(client, teacher, course.course_id, bad)).status_code == 422
    assert (await client.get(f'/api/courses/{course.course_id}/draft', headers=teacher.headers)).json()['revision'] == draft['revision']


async def test_test_changes_keep_attempt_definition_and_homework_submission(client, create_user, create_course_with_material,
                                                                           session_factory, enroll_student):
    teacher, admin, student = await create_user('teacher'), await create_user('admin'), await create_user('student')
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    test_url = f'/api/test/courses/{course.course_id}/modules/{course.module_id}/materials/{course.material_id}/tests'
    quiz = await client.post(test_url, headers=teacher.headers,
                             json={'title': 'Old quiz', 'num_questions': 1, 'pass_threshold': 50})
    test_id = quiz.json()['id']
    async with session_factory() as db:
        db.add(AttemptRecord(user_id=student.id, test_id=test_id, score=88, passed=True, finished_at=datetime.now(timezone.utc)))
        assignment = HomeworkAssignment(course_id=course.course_id, module_id=course.module_id, material_id=course.material_id,
            description='Original homework', deadline=datetime(2099, 1, 1, tzinfo=timezone.utc), allowed_formats=['text'])
        db.add(assignment)
        await db.flush()
        db.add(HomeworkSubmission(assignment_id=assignment.id, student_id=student.id, text_answer='Preserved answer'))
        await db.commit()
    draft = await open_draft(client, teacher, course.course_id)
    material = draft['content']['modules'][0]['materials'][0]
    material['tests'][0]['title'] = 'New quiz'
    material['tests'][0]['status'] = 'published'
    material['tests'][0]['questions'] = [{'text': 'Reviewed question', 'type': 'single', 'position': 1,
        'options': [{'content': 'Correct', 'is_correct': True}, {'content': 'Wrong', 'is_correct': False}]}]
    material['homework'][0]['description'] = 'New homework'
    saved = (await save(client, teacher, course.course_id, draft)).json()
    released = await publish(client, admin, course.course_id, saved['revision'])
    assert released.status_code == 201, released.text
    async with session_factory() as db:
        attempt = await db.scalar(select(AttemptRecord))
        assert attempt.score == 88
        assert (await db.get(DBTest, attempt.test_id)).title == 'Old quiz'
        work = await db.scalar(select(HomeworkSubmission))
        assert work.text_answer == 'Preserved answer'
        assert (await db.get(HomeworkAssignment, work.assignment_id)).description == 'Original homework'
        old_assignment_id = work.assignment_id
        assert await db.scalar(select(func.count()).select_from(DBTest)) == 2
    submissions_url = (f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}'
                       f'/materials/{course.material_id}/homework/{old_assignment_id}/submissions')
    submissions = await client.get(submissions_url, headers=teacher.headers)
    assert submissions.status_code == 200, submissions.text
    assert submissions.json()['submissions'][0]['text_answer'] == 'Preserved answer'
    mine = await client.get(course.material_path + f'/homework/{old_assignment_id}/submission', headers=student.headers)
    assert mine.status_code == 200, mine.text
    assert mine.json()['text_answer'] == 'Preserved answer'


async def test_removed_structure_is_hidden_and_can_be_restored(client, create_user, create_course_with_material):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    course = await create_course_with_material(teacher)
    draft = await open_draft(client, teacher, course.course_id)
    first = (await client.get(f'/api/courses/{course.course_id}/versions', headers=teacher.headers)).json()[0]
    draft['content']['modules'].append({**lesson('Extra', 'New content'), 'position': 2})
    saved = (await save(client, teacher, course.course_id, draft)).json()
    assert (await publish(client, admin, course.course_id, saved['revision'])).status_code == 201
    current = await open_draft(client, teacher, course.course_id)
    assert len(current['content']['modules']) == 2
    restore = await client.post(f"/api/courses/{course.course_id}/versions/{first['id']}/restore",
                                headers=admin.headers, json={'expected_revision': current['revision']})
    assert restore.status_code == 201, restore.text
    restored = await open_draft(client, teacher, course.course_id)
    assert len(restored['content']['modules']) == 1


async def test_regular_creation_also_requires_publication(client, create_user):
    teacher = await create_user('teacher')
    response = await client.post('/api/teacher/courses', headers=teacher.headers, json={'title': 'New course'})
    assert response.status_code == 201
    cid = response.json()['id']
    assert (await client.get(f'/api/public/courses/{cid}')).status_code == 404
    draft = await client.get(f'/api/courses/{cid}/draft', headers=teacher.headers)
    assert draft.status_code == 200 and draft.json()['revision'] == 1
    module = await client.post(f'/api/teacher/courses/{cid}/modules', headers=teacher.headers,
                                json={'title': 'Bypass', 'position': 1})
    assert module.status_code == 409


async def test_ai_generation_saves_only_draft_and_requires_review(client, create_user, session_factory, monkeypatch):
    from AI.ai_service import AIService
    from tests.helpers import ai_test_payload
    teacher, admin = await create_user('teacher'), await create_user('admin')
    created = (await client.post('/api/course-drafts', headers=teacher.headers, json={'title': 'AI draft'})).json()
    cid = created['course_id']
    created['content']['modules'] = [lesson()]
    saved = (await save(client, teacher, cid, created)).json()
    async def generate(*args, **kwargs):
        return ai_test_payload(3)
    monkeypatch.setattr(AIService, 'generate_test', generate)
    result = await client.post(f'/api/courses/{cid}/draft/generate-test', headers=teacher.headers,
        json={'expected_revision': saved['revision'], 'module_position': 1, 'material_position': 1, 'num_questions': 3})
    assert result.status_code == 200, result.text
    draft = result.json()
    generated = draft['content']['modules'][0]['materials'][0]['tests'][0]
    assert generated['status'] == 'draft' and generated['generated_by_nn']
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(DBTest)) == 0
        assert (await db.get(Course, cid)).published_number is None
    generated['status'] = 'published'
    saved = (await save(client, teacher, cid, draft)).json()
    assert (await publish(client, admin, cid, saved['revision'])).status_code == 201
    async with session_factory() as db:
        assert (await db.scalar(select(DBTest))).generated_by_nn


async def test_theme_only_restore_keeps_other_draft_edits_for_review(client, create_user, create_course_with_material):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    course = await create_course_with_material(teacher)
    draft = await open_draft(client, teacher, course.course_id)
    draft['content']['theme'] = {'palette': {'primary': '#000000', 'background': '#FFFFFF', 'accent': '#111111'}}
    saved = (await save(client, teacher, course.course_id, draft)).json()
    first = await publish(client, admin, course.course_id, saved['revision'])
    assert first.status_code == 201
    draft = await open_draft(client, teacher, course.course_id)
    draft['content']['theme']['palette']['primary'] = '#222222'
    saved = (await save(client, teacher, course.course_id, draft)).json()
    assert (await publish(client, admin, course.course_id, saved['revision'])).status_code == 201
    draft = await open_draft(client, teacher, course.course_id)
    draft['content']['title'] = 'Pending editorial change'
    saved = (await save(client, teacher, course.course_id, draft)).json()
    restored = await client.post(f"/api/courses/{course.course_id}/versions/{first.json()['id']}/restore-theme",
        headers=teacher.headers, json={'expected_revision': saved['revision']})
    assert restored.status_code == 200, restored.text
    assert restored.json()['content']['title'] == 'Pending editorial change'
    assert restored.json()['content']['theme']['palette']['primary'] == '#000000'
    assert (await client.get(f'/api/courses/{course.course_id}/theme')).json()['palette']['primary'] == '#222222'
    assert (await publish(client, admin, course.course_id, restored.json()['revision'])).status_code == 201
    assert (await client.get(f'/api/courses/{course.course_id}/theme')).json()['palette']['primary'] == '#000000'


async def test_ai_generation_rejects_an_edit_made_during_provider_wait(client, create_user, monkeypatch):
    from AI.ai_service import AIService
    from tests.helpers import ai_test_payload
    teacher = await create_user('teacher')
    draft = (await client.post('/api/course-drafts', headers=teacher.headers, json={'title': 'Initial'})).json()
    cid = draft['course_id']
    draft['content']['modules'] = [lesson()]
    draft = (await save(client, teacher, cid, draft)).json()
    async def generate(*args, **kwargs):
        changed = deepcopy(draft)
        changed['content']['title'] = 'Concurrent editorial change'
        assert (await save(client, teacher, cid, changed)).status_code == 200
        return ai_test_payload(3)
    monkeypatch.setattr(AIService, 'generate_test', generate)
    generated = await asyncio.wait_for(client.post(f'/api/courses/{cid}/draft/generate-test', headers=teacher.headers,
        json={'expected_revision': draft['revision'], 'module_position': 1, 'material_position': 1, 'num_questions': 3}), 10)
    assert generated.status_code == 409
    current = await open_draft(client, teacher, cid)
    assert current['content']['title'] == 'Concurrent editorial change'
    assert current['content']['modules'][0]['materials'][0]['tests'] == []


async def test_default_plan_keeps_course_versions_but_restricts_theme_changes(client, create_user):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    assert (await client.put('/api/admin/tenants/1/plan', headers=admin.headers, json={'plan': 'Default'})).status_code == 200
    draft = (await client.post('/api/course-drafts', headers=teacher.headers, json={'title': 'Default course'})).json()
    cid = draft['course_id']
    draft['content']['modules'] = [lesson()]
    draft['content']['theme'] = {'palette': {'primary': '#000000', 'background': '#FFFFFF', 'accent': '#111111'}}
    assert (await save(client, teacher, cid, draft)).status_code == 403
    current = await open_draft(client, teacher, cid)
    assert current['revision'] == 1
    current['content']['modules'] = [lesson()]
    saved = (await save(client, teacher, cid, current)).json()
    assert (await publish(client, admin, cid, saved['revision'])).status_code == 201


async def test_missing_source_file_can_be_removed_from_draft_before_publication(client, create_user,
        create_course_with_material, session_factory):
    from models import MaterialFile
    teacher, admin = await create_user('teacher'), await create_user('admin')
    course = await create_course_with_material(teacher)
    response = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                                  files={'file': ('lost.txt', b'lost', 'text/plain')})
    fid = response.json()['id']
    async with session_factory() as db:
        db.add(MaterialFile(material_id=course.material_id, file_id=fid))
        await db.commit()
        Path((await db.get(File, fid)).file_path).unlink()
    draft = await open_draft(client, teacher, course.course_id)
    assert (await publish(client, admin, course.course_id, draft['revision'])).status_code == 422
    draft['content']['modules'][0]['materials'][0]['file_ids'] = []
    saved = await save(client, teacher, course.course_id, draft)
    assert saved.status_code == 200, saved.text
    assert (await publish(client, admin, course.course_id, saved.json()['revision'])).status_code == 201

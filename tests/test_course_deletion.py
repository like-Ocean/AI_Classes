import asyncio

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from models import Course, CourseDraft, CourseDraftFile, CourseVersion, File
from service import course_service, course_version_service
from tests.test_course_versions import lesson, publish, save


async def new_draft(client, teacher):
    response = await client.post('/api/course-drafts', headers=teacher.headers, json={'title': 'Удаляемый черновик'})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize('entrypoint', ['/api/course-drafts', '/api/teacher/courses'])
async def test_owner_deletes_never_published_course_and_releases_files(entrypoint, client, create_user, session_factory):
    teacher = await create_user('teacher')
    created = await client.post(entrypoint, headers=teacher.headers, json={'title': 'Черновик с файлом'})
    assert created.status_code == 201, created.text
    cid = created.json().get('course_id', created.json().get('id'))
    draft = (await client.get(f'/api/courses/{cid}/draft', headers=teacher.headers)).json()
    uploaded = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                                 files={'file': ('source.txt', b'Keep source file', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    fid = uploaded.json()['id']
    draft['content']['modules'] = [lesson()]
    draft['content']['modules'][0]['materials'][0]['file_ids'] = [fid]
    assert (await save(client, teacher, cid, draft)).status_code == 200
    assert (await client.put(f'/api/teacher/courses/{cid}', headers=teacher.headers,
                             json={'title': 'Direct edit is still forbidden'})).status_code == 409
    deleted = await client.delete(f'/api/teacher/courses/{cid}', headers=teacher.headers)
    assert deleted.status_code == 200, deleted.text
    async with session_factory() as db:
        assert await db.get(Course, cid) is None
        assert await db.get(CourseDraft, cid) is None
        assert await db.scalar(select(func.count()).select_from(CourseDraftFile).where(CourseDraftFile.course_id == cid)) == 0
        assert await db.get(File, fid) is not None
    assert (await client.get(f'/api/files/{fid}/download', headers=teacher.headers)).content == b'Keep source file'
    assert (await client.get(f'/api/courses/{cid}/draft', headers=teacher.headers)).status_code == 404
    assert (await client.delete(f'/api/teacher/courses/{cid}', headers=teacher.headers)).status_code == 404


async def test_only_owner_in_current_organization_can_delete_draft(client, create_user):
    teacher, other, admin = await create_user('teacher'), await create_user('teacher'), await create_user('admin')
    student = await create_user('student')
    draft = await new_draft(client, teacher)
    cid = draft['course_id']
    assert (await client.post(f'/api/teacher/courses/{cid}/editors', headers=teacher.headers,
                              json={'user_id': other.id})).status_code == 201
    for user in [other, admin, student]:
        assert (await client.delete(f'/api/teacher/courses/{cid}', headers=user.headers)).status_code == 403
    org = await client.post('/api/admin/tenants', headers=admin.headers,
                            json={'name': 'Other', 'hostname': 'other-delete.example'})
    assert org.status_code == 201, org.text
    assert (await client.put(f'/api/admin/tenants/{org.json()["id"]}/members/{teacher.id}', headers=admin.headers,
                             json={'role': 'teacher'})).status_code == 200
    assert (await client.delete(f'/api/teacher/courses/{cid}', headers={**teacher.headers, 'Host': 'other-delete.example'})).status_code == 404
    assert (await client.delete(f'/api/teacher/courses/{cid}', headers=teacher.headers)).status_code == 200


async def test_published_course_and_history_cannot_be_deleted(client, create_user, session_factory):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    draft = await new_draft(client, teacher)
    cid = draft['course_id']
    draft['content']['modules'] = [lesson()]
    saved = await save(client, teacher, cid, draft)
    version = await publish(client, admin, cid, saved.json()['revision'])
    assert version.status_code == 201, version.text
    response = await client.delete(f'/api/teacher/courses/{cid}', headers=teacher.headers)
    assert response.status_code == 409 and 'publication history' in response.json()['detail']
    # History remains protected even if the pointer is absent (e.g. future unpublishing).
    async with session_factory() as db:
        await db.execute(text("SELECT set_config('lotos.publish_write','on',true)"))
        await db.execute(text('UPDATE courses SET published_number=NULL WHERE id=:id'), {'id': cid})
        await db.commit()
    assert (await client.delete(f'/api/teacher/courses/{cid}', headers=teacher.headers)).status_code == 409
    # Database protection also applies without the API and despite the publication flag.
    async with session_factory() as db:
        await db.execute(text("SELECT set_config('lotos.publish_write','on',true)"))
        with pytest.raises(IntegrityError) as error:
            await db.execute(text('DELETE FROM courses WHERE id=:id'), {'id': cid})
        assert 'Published courses cannot be deleted' in str(error.value)
        await db.rollback()
        assert await db.get(CourseVersion, version.json()['id']) is not None
        assert await db.get(Course, cid) is not None


@pytest.mark.parametrize('winner', ['delete', 'publish'])
async def test_delete_and_publish_serialize_on_course(winner, client, create_user, session_factory, monkeypatch):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    draft = await new_draft(client, teacher)
    cid = draft['course_id']
    draft['content']['modules'] = [lesson()]
    saved = await save(client, teacher, cid, draft)
    entered, release = asyncio.Event(), asyncio.Event()
    original = course_service.check_course_access if winner == 'delete' else course_version_service.locked_course

    async def hold_lock(*args, **kwargs):
        course = await original(*args, **kwargs)
        entered.set()
        await asyncio.wait_for(release.wait(), 10)
        return course

    if winner == 'delete':
        monkeypatch.setattr(course_service, 'check_course_access', hold_lock)
    else:
        monkeypatch.setattr(course_version_service, 'locked_course', hold_lock)

    async def remove():
        return await client.delete(f'/api/teacher/courses/{cid}', headers=teacher.headers)

    async def release_version():
        return await publish(client, admin, cid, saved.json()['revision'])

    first = asyncio.create_task(remove() if winner == 'delete' else release_version())
    try:
        await asyncio.wait_for(entered.wait(), 10)
        second = asyncio.create_task(release_version() if winner == 'delete' else remove())
    finally:
        release.set()
    results = await asyncio.wait_for(asyncio.gather(first, second), 15)
    assert [r.status_code for r in results] == ([200, 404] if winner == 'delete' else [201, 409]), [r.text for r in results]
    async with session_factory() as db:
        assert (await db.get(Course, cid) is not None) == (winner == 'publish')
        count = await db.scalar(select(func.count()).select_from(CourseVersion).where(CourseVersion.course_id == cid))
        assert count == (1 if winner == 'publish' else 0)

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from core import email_service
from core.time_utils import utcnow
from helpers.notifications.delivery import process_tenant
from helpers.notifications.posts import enqueue_post
from models import (CourseEditor, CourseEnrollment, Post, HomeworkAssignment, HomeworkSubmission, Notification,
                    Test as Quiz, TestAttempt as Attempt)
from tests.test_comments import _enrolled_student_and_course
from tests.test_journal import journal

ROOT = '/api/notifications'


@pytest.fixture
async def group(create_user, create_course_with_material, enroll_student):
    return await _enrolled_student_and_course(create_user, create_course_with_material, enroll_student)


async def items(client, user, **params):
    response = await client.get(ROOT, headers=user.headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()['items']


async def test_inbox_access_cursor_and_read(client, group, create_user, create_test_record):
    teacher, student, course = group
    await create_test_record(course)
    assert (await client.get(ROOT)).status_code == 401
    h = student.headers
    page = (await client.get(ROOT + '?limit=1', headers=h)).json()
    assert page['unread'] == 2 and page['items'][0]['kind'] == 'test'
    nid = page['next_before_id']
    assert (await items(client, student, before_id=nid))[0]['kind'] == 'enrolled'
    url = f'{ROOT}/{nid}/read'
    assert (await client.post(url, headers=teacher.headers)).status_code == 404
    admin = await create_user('admin')
    other = (await client.post('/api/admin/tenants', headers=admin.headers,
                               json=dict(hostname='school.example', name='Школа'))).json()
    assert (await client.put(f"/api/admin/tenants/{other['id']}/members/{student.id}", headers=admin.headers,
                             json={'role': 'student'})).status_code == 200
    foreign = {**h, 'Host': 'school.example'}
    assert (await client.get(ROOT, headers=foreign)).json()['unread'] == 0
    assert (await client.post(url, headers=foreign)).status_code == 404
    for _ in range(2):
        assert (await client.post(url, headers=h)).status_code == 204
    assert len(await items(client, student, only_unread=True)) == 1
    assert (await client.post(ROOT + '/read-all', headers=h)).status_code == 204
    assert (await client.get(ROOT + '/unread-count', headers=h)).json()['unread'] == 0


async def test_sessions_grades_and_reminder(client, journal, session_factory):
    owner, student, course, base, lesson = journal
    url = f'{base}/sessions/{lesson["id"]}'
    r = await client.patch(url, headers=owner.headers,
                           json={'starts_at': (utcnow() + timedelta(minutes=30)).isoformat()})
    assert r.status_code == 200
    await asyncio.gather(process_tenant(1, session_factory), process_tenant(1, session_factory))
    await process_tenant(1, session_factory)
    assert (await client.post(base + '/grades', headers=owner.headers,
                              json=dict(student_id=student.id, value=90))).status_code == 201
    assert (await client.delete(url, headers=owner.headers)).status_code == 200
    assert [n['kind'] for n in await items(client, student)] == [
        'cancelled', 'grade', 'session_reminder', 'rescheduled', 'session', 'enrolled']


async def test_replies_and_reactions(client, group, create_user, enroll_student, create_test_record):
    teacher, student, course = group
    peer = await create_user('student')
    await enroll_student(peer, teacher, course.course_id)
    url = course.material_path + '/comments'
    parent = (await client.post(url, headers=student.headers, json={'content': 'Пример'})).json()['id']
    data = dict(parent_id=parent, content='Ответ', is_anonymous=True)
    tid = await create_test_record(course)
    bad = await client.post(f'{course.material_path}/tests/{tid}/comments', headers=peer.headers, json=data)
    assert bad.status_code == 404
    reply = await client.post(url, headers=peer.headers, json=data)
    assert reply.status_code == 201 and reply.json()['parent_id'] == parent
    assert (await client.post(url, headers=student.headers, json=data)).status_code == 201
    reaction = f'/api/students/comments/{parent}/reaction'
    assert (await client.post(reaction, json={'is_like': True}, headers=peer.headers)).status_code == 200
    assert len(await items(client, student, kind='reaction')) == 1
    replies = await items(client, student, kind='reply')
    assert len(replies) == 1 and replies[0]['entity_id'] == parent
    assert 'user_id' not in replies[0] and 'content' not in replies[0]


async def test_email_retry_opt_out_and_concurrency(client, group, session_factory, create_test_record, monkeypatch):
    teacher, student, course = group
    h = student.headers
    url = ROOT + '/settings/test'
    assert (await client.get(ROOT + '/settings', headers=h)).json()['test'] == dict(in_app=True, email=False)
    assert (await client.put(url, headers=h, json=dict(email=True, in_app=False))).status_code == 200
    await create_test_record(course)
    assert not await items(client, student, kind='test')
    calls = []

    def send(address, subject, body, *, message_id):
        calls.append(message_id)
        if len(calls) == 1:
            raise OSError('temporary')

    monkeypatch.setattr(email_service, '_smtp_is_configured', lambda: True)
    monkeypatch.setattr(email_service, '_send_email_sync', send)
    await process_tenant(1, session_factory)
    async with session_factory() as db:
        n = await db.scalar(select(Notification).where(Notification.kind == 'test'))
        assert n.email_due > utcnow() and n.attempts == 1 and not n.sent_at
        n.email_due = utcnow() - timedelta(seconds=1)
        await db.commit()
    await asyncio.gather(process_tenant(1, session_factory), process_tenant(1, session_factory))
    assert len(calls) == 2 and calls[0] == calls[1]
    await create_test_record(course)
    assert (await client.put(url, headers=h, json=dict(email=False, in_app=False))).status_code == 200
    await create_test_record(course)
    await process_tenant(1, session_factory)
    assert len(calls) == 2
    assert not await items(client, student, kind='test')


async def test_deadlines_and_results(client, group, create_test_record, session_factory):
    teacher, student, course = group
    tid = await create_test_record(course)
    due = utcnow() + timedelta(hours=2)
    async with session_factory() as db:
        test = await db.get(Quiz, tid)
        test.rules = {'closes_at': due.isoformat()}
        homework = HomeworkAssignment(course_id=course.course_id, module_id=course.module_id,
            material_id=course.material_id, description='Пример', allowed_formats=['text'], deadline=due)
        db.add(homework)
        await db.commit()
    await process_tenant(1, session_factory)
    await process_tenant(1, session_factory)
    async with session_factory() as db:
        submission = HomeworkSubmission(assignment_id=homework.id, student_id=student.id, text_answer='Ответ')
        db.add(submission)
        await db.flush()
        submission.review_result = 'credit'
        submission.reviewed_at = utcnow()
        db.add(Attempt(test_id=tid, user_id=student.id, started_at=utcnow() - timedelta(minutes=5),
                       deadline_at=utcnow() - timedelta(seconds=5)))
        await db.commit()
    await process_tenant(1, session_factory)
    assert sorted(n['kind'] for n in await items(client, student)) == [
        'enrolled', 'homework', 'homework_deadline', 'result', 'review', 'test', 'test_deadline']


async def test_rejected_application_and_material(client, group, create_user):
    teacher, student, course = group
    other = await create_user('student')
    application = await client.post(f'/api/students/courses/{course.course_id}/apply', headers=other.headers)
    result = await client.post(f"/api/teacher/applications/{application.json()['id']}/reject",
                               headers=teacher.headers)
    assert result.status_code == 200
    path = f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}/materials'
    created = await client.post(path, headers=teacher.headers,
                                json=dict(title='Материал', type='text', position=2, text_content='Пример'))
    assert created.status_code == 201, created.text
    assert [n['kind'] for n in await items(client, other)] == ['rejected']
    assert (await items(client, student))[0]['kind'] == 'material'


async def test_cancelled_lesson_suppresses_queued_mail(client, journal, session_factory, monkeypatch):
    owner, student, _, base, lesson = journal
    url = f'{base}/sessions/{lesson["id"]}'
    await client.put(ROOT + '/settings/session_reminder', headers=student.headers,
                     json=dict(in_app=True, email=True))
    await client.patch(url, headers=owner.headers,
                       json={'starts_at': (utcnow() + timedelta(minutes=20)).isoformat()})
    monkeypatch.setattr(email_service, '_smtp_is_configured', lambda: False)
    await process_tenant(1, session_factory)
    assert (await items(client, student, kind='session_reminder'))[0]['due_at']
    assert (await client.delete(url, headers=owner.headers)).status_code == 200
    calls = []
    monkeypatch.setattr(email_service, '_smtp_is_configured', lambda: True)
    monkeypatch.setattr(email_service, '_send_email_sync', lambda *args, **kwargs: calls.append(args))
    await process_tenant(1, session_factory)
    assert not calls
    async with session_factory() as db:
        reminder = await db.scalar(select(Notification).where(Notification.kind == 'session_reminder'))
        assert reminder.email_due is None and reminder.attempts == 0


async def test_notification_swagger(client):
    schema = (await client.get('/openapi.json')).json()
    assert 'get' in schema['paths'][ROOT]
    assert 'put' in schema['paths'][ROOT + '/settings/{kind}']
    assert 'parent_id' in schema['components']['schemas']['CreateCommentRequest']['properties']


async def test_email_stops_after_five_failures(client, group, session_factory, create_test_record, monkeypatch):
    _, student, course = group
    await client.put(ROOT + '/settings/test', headers=student.headers, json=dict(email=True, in_app=True))
    await create_test_record(course)

    def fail(*args, **kwargs):
        raise OSError('SMTP unavailable')

    monkeypatch.setattr(email_service, '_smtp_is_configured', lambda: True)
    monkeypatch.setattr(email_service, '_send_email_sync', fail)
    for count in range(1, 7):
        await process_tenant(1, session_factory)
        async with session_factory() as db:
            notice = await db.scalar(select(Notification).where(Notification.kind == 'test'))
            assert notice.attempts == min(count, 5)
            assert notice.sent_at is None
            if count < 5:
                assert notice.email_due > utcnow()
                notice.email_due = utcnow() - timedelta(seconds=1)
                await db.commit()
            else:
                assert notice.email_due is None
    assert len(await items(client, student, kind='test')) == 1


async def test_notification_rolls_back_with_source(client, group, session_factory):
    teacher, student, course = group
    async with session_factory() as db:
        db.add(Quiz(title='Пробный тест', status='published', created_by=teacher.id,
                    num_questions=1, pass_threshold=70, module_id=course.module_id,
                    material_id=course.material_id))
        await db.flush()
        assert await db.scalar(select(Notification.id).where(Notification.kind == 'test'))
        await db.rollback()
    assert not await items(client, student, kind='test')


async def test_course_post_recipients_and_revocation(client, group, create_user, session_factory, monkeypatch):
    teacher, student, course = group
    outsider = await create_user('student')
    editor = await create_user('teacher')
    for user in (editor, student):
        assert (await client.put(ROOT + '/settings/new_post', headers=user.headers,
                                 json=dict(email=True, in_app=True))).is_success
    async with session_factory.begin() as db:
        db.add(CourseEditor(user_id=editor.id, course_id=course.course_id))
    result = await client.post('/api/posts/', headers=teacher.headers, json=dict(
        title='Update', body='Details', audience='course', course_id=course.course_id))
    assert result.status_code == 201, result.text
    post_id = result.json()['id']
    async with session_factory(info={'tenant_id': 1}) as db, db.begin():
        await enqueue_post(db, await db.get(Post, post_id))
    assert (await client.patch(f'/api/posts/{post_id}', headers=teacher.headers,
                               json={'title': 'Edited'})).is_success
    for user in (student, editor):
        notice, = await items(client, user, kind='new_post')
        assert notice['link'] == f'/feed/{post_id}'
        assert notice['entity_id'] == post_id and notice['course_id'] == course.course_id
    for user in (teacher, outsider):
        assert not await items(client, user, kind='new_post')
    async with session_factory.begin() as db:
        await db.execute(delete(CourseEnrollment).where(CourseEnrollment.user_id == student.id))
    calls = []
    monkeypatch.setattr(email_service, '_smtp_is_configured', lambda: True)
    monkeypatch.setattr(email_service, '_send_email_sync',
                        lambda address, *args, **kwargs: calls.append(address))
    await process_tenant(1, session_factory)
    assert calls == [editor.email]
    assert not await items(client, student, kind='new_post')
    assert (await client.get(ROOT + '/unread-count', headers=student.headers)).json()['unread'] == 1


async def test_global_post_tenant_and_channels(client, create_user):
    admin = await create_user('admin')
    student = await create_user('student')
    muted = await create_user('teacher')
    url = ROOT + '/settings/new_post'
    assert (await client.put(url, headers=muted.headers, json=dict(email=False, in_app=False))).is_success
    other = (await client.post('/api/admin/tenants', headers=admin.headers,
                               json=dict(hostname='school.example', name='Школа'))).json()
    assert (await client.put(f"/api/admin/tenants/{other['id']}/members/{student.id}",
                             headers=admin.headers, json={'role': 'student'})).is_success
    foreign = {**admin.headers, 'Host': 'school.example'}
    payload = dict(title='Update', body='Details', audience='global')
    assert (await client.post('/api/posts/', headers=foreign, json=payload)).status_code == 201
    school = await client.get(ROOT, headers={**student.headers, 'Host': 'school.example'})
    assert len(school.json()['items']) == 1
    assert not await items(client, student, kind='new_post')
    result = await client.post('/api/posts/', headers=admin.headers, json=payload)
    notice, = await items(client, student, kind='new_post')
    assert notice['course_id'] is None and notice['course_title'] is None
    assert notice['link'] == f"/feed/{result.json()['id']}"
    assert not await items(client, muted, kind='new_post')
    assert not await items(client, admin, kind='new_post')
    assert (await client.delete(f"/api/posts/{result.json()['id']}", headers=admin.headers)).is_success
    assert not await items(client, student, kind='new_post')

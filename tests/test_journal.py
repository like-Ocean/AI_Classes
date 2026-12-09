import asyncio
import csv
from io import StringIO

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from models import CourseEditor, CourseEnrollment, JournalAttendance, JournalGrade, JournalHistory, JournalSession, Role, User
from models.common import RoleType


@pytest.fixture
async def journal(client, create_user, create_course_with_material, enroll_student):
    owner = await create_user('teacher')
    student = await create_user('student')
    course = await create_course_with_material(owner)
    await enroll_student(student, owner, course.course_id)
    base = f'/api/courses/{course.course_id}/journal'
    response = await client.post(f'{base}/sessions', headers=owner.headers,
                                 json={'topic': 'Vectors', 'starts_at': '2026-12-10T10:00:00+05:00'})
    assert response.status_code == 201, response.text
    return owner, student, course, base, response.json()


async def test_session_timezone_edit_and_history(journal, client):
    owner, _, _, base, lesson = journal
    assert lesson['timezone'] == 'Asia/Yekaterinburg'
    assert lesson['starts_at'] == '2026-12-10T05:00:00Z'
    assert lesson['local_starts_at'] == '2026-12-10T10:00:00+05:00'
    changed = await client.patch(f'{base}/sessions/{lesson["id"]}', headers=owner.headers,
                                 json={'topic': 'Matrices', 'starts_at': '2026-12-11T08:00:00Z'})
    assert changed.status_code == 200, changed.text
    assert changed.json()['local_starts_at'] == '2026-12-11T13:00:00+05:00'
    events = (await client.get(f'{base}/history', params={'entity_type': 'session'}, headers=owner.headers)).json()['items']
    assert [event['action'] for event in events] == ['update', 'create']
    assert events[0]['before']['topic'] == 'Vectors'
    assert events[0]['after']['topic'] == 'Matrices'
    assert events[0]['actor_id'] == owner.id


@pytest.mark.parametrize('changes', [
    {'starts_at': '9999-12-31T23:59:59Z'}, {'starts_at': '0001-01-01T00:00:00+05:00'},
    {'starts_at': '2026-12-10T10:00:00'}, {'timezone': 'No/Such_Zone'}, {'topic': ' '},
    {'timezone': 'Asia/Yekaterinburg', 'starts_at': '2026-12-10T10:00:00+03:00'},
    {'timezone': 'America/New_York', 'starts_at': '2026-03-08T02:30:00-05:00'},
])
async def test_session_rejects_naive_invalid_and_nonexistent_times(changes, journal, client):
    owner, _, _, base, lesson = journal
    payload = {'topic': 'Test', 'starts_at': '2026-12-10T10:00:00+05:00', **changes}
    result = await client.post(f'{base}/sessions', json=payload, headers=owner.headers)
    assert result.status_code == 422, result.text
    patched = await client.patch(f'{base}/sessions/{lesson["id"]}', json=changes, headers=owner.headers)
    assert patched.status_code == 422, patched.text


async def test_dst_ambiguous_times_have_distinct_instants(journal, client):
    owner, _, _, base, _ = journal
    results = []
    for offset in ('-04:00', '-05:00'):
        response = await client.post(f'{base}/sessions', headers=owner.headers,
            json={'topic': 'DST', 'starts_at': f'2026-11-01T01:30:00{offset}', 'timezone': 'America/New_York'})
        assert response.status_code == 201, response.text
        results.append(response.json()['starts_at'])
    assert results == ['2026-11-01T05:30:00Z', '2026-11-01T06:30:00Z']


async def test_unmarked_is_not_absent_bulk_override_and_clear(journal, client, create_user, enroll_student):
    owner, student, course, base, lesson = journal
    second = await create_user('student')
    await enroll_student(second, owner, course.course_id)
    url = f'{base}/sessions/{lesson["id"]}/attendance'
    report = (await client.get(url, headers=owner.headers)).json()
    assert report['total'] == 2 and all(item['status'] is None for item in report['items'])
    payload = {'all_students_status': 'present', 'entries': [{'student_id': second.id, 'status': 'late'}]}
    marked = await client.put(url, json=payload, headers=owner.headers)
    assert marked.status_code == 200 and marked.json()['changed_count'] == 2, marked.text
    repeated = await client.put(url, json=payload, headers=owner.headers)
    assert repeated.json()['changed_count'] == 0
    report = (await client.get(url, headers=owner.headers)).json()
    assert {item['student_id']: item['status'] for item in report['items']} == {student.id: 'present', second.id: 'late'}
    assert (await client.delete(f'{url}/{second.id}', headers=owner.headers)).status_code == 200
    report = (await client.get(url, headers=owner.headers)).json()
    assert {item['student_id']: item['status'] for item in report['items']}[second.id] is None
    events = (await client.get(f'{base}/history', params={'entity_type': 'attendance'}, headers=owner.headers)).json()['items']
    assert len(events) == 3 and events[0]['action'] == 'delete'
    assert events[0]['before']['status'] == 'late' and events[0]['after'] is None


async def test_bulk_foreign_student_is_atomic(journal, client, create_user, db_session):
    owner, student, _, base, lesson = journal
    outsider = await create_user('student')
    response = await client.put(f'{base}/sessions/{lesson["id"]}/attendance', headers=owner.headers,
        json={'all_students_status': 'present', 'entries': [{'student_id': outsider.id, 'status': 'late'}]})
    assert response.status_code == 422
    assert await db_session.scalar(select(func.count()).select_from(JournalAttendance)) == 0
    assert await db_session.scalar(select(func.count()).select_from(JournalHistory).where(JournalHistory.entity_type == 'attendance')) == 0


@pytest.mark.parametrize('payload', [
    {}, {'entries': []}, {'all_students_status': 'unknown'},
    {'entries': [{'student_id': 1, 'status': 'present'}, {'student_id': 1, 'status': 'late'}]},
    {'all_students_status': 'present', 'value': 90},
])
async def test_invalid_bulk_input(payload, journal, client):
    owner, _, _, base, lesson = journal
    assert (await client.put(f'{base}/sessions/{lesson["id"]}/attendance', json=payload, headers=owner.headers)).status_code == 422


async def test_grade_independent_of_attendance_and_audited(journal, client):
    owner, student, _, base, lesson = journal
    response = await client.post(f'{base}/grades', headers=owner.headers,
        json={'student_id': student.id, 'value': 0, 'comment': 'First'})
    assert response.status_code == 201, response.text
    grade = response.json()
    assert grade['session_id'] is None and grade['value'] == 0
    updated = await client.patch(f'{base}/grades/{grade["id"]}', headers=owner.headers,
        json={'value': 100, 'session_id': lesson['id'], 'comment': None})
    assert updated.status_code == 200 and updated.json()['value'] == 100, updated.text
    assert updated.json()['comment'] is None
    report = (await client.get(f'{base}/sessions/{lesson["id"]}/attendance', headers=owner.headers)).json()
    assert report['items'][0]['status'] is None
    events = (await client.get(f'{base}/history', params={'entity_type': 'grade', 'record_id': grade['id']}, headers=owner.headers)).json()['items']
    assert events[0]['before']['value'] == 0 and events[0]['after']['value'] == 100
    assert (await client.delete(f'{base}/grades/{grade["id"]}', headers=owner.headers)).status_code == 200
    assert (await client.get(f'{base}/grades', headers=owner.headers)).json()['items'] == []
    assert (await client.patch(f'{base}/grades/{grade["id"]}', json={'value': 50}, headers=owner.headers)).status_code == 404
    history = (await client.get(f'{base}/history', params={'entity_type': 'grade'}, headers=owner.headers)).json()['items']
    assert [item['action'] for item in history] == ['delete', 'update', 'create']


@pytest.mark.parametrize('value', [-1, 101, 90.5, True, '90', None])
async def test_invalid_grades(value, journal, client):
    owner, student, _, base, _ = journal
    result = await client.post(f'{base}/grades', headers=owner.headers, json={'student_id': student.id, 'value': value})
    assert result.status_code == 422


async def test_grades_require_enrollment_and_same_course_session(journal, client, create_user, create_course_with_material):
    owner, student, _, base, _ = journal
    outsider = await create_user('student')
    result = await client.post(f'{base}/grades', headers=owner.headers, json={'student_id': outsider.id, 'value': 50})
    assert result.status_code == 422
    other_course = await create_course_with_material(owner)
    other_base = f'/api/courses/{other_course.course_id}/journal'
    foreign_session = (await client.post(f'{other_base}/sessions', headers=owner.headers,
        json={'topic': 'Other', 'starts_at': '2026-12-12T10:00:00+05:00'})).json()
    result = await client.post(f'{base}/grades', headers=owner.headers,
        json={'student_id': student.id, 'value': 50, 'session_id': foreign_session['id']})
    assert result.status_code == 404
    grade = (await client.post(f'{base}/grades', headers=owner.headers, json={'student_id': student.id, 'value': 50})).json()
    assert (await client.patch(f'{base}/grades/{grade["id"]}', headers=owner.headers,
                              json={'session_id': foreign_session['id']})).status_code == 404
    assert (await client.patch(f'{other_base}/grades/{grade["id"]}', headers=owner.headers, json={'value': 20})).status_code == 404
    assert (await client.get(f'{other_base}/sessions/{foreign_session["id"]}', headers=owner.headers)).status_code == 200


async def test_staff_permissions_and_revocation(journal, client, db_session, create_user):
    owner, student, course, base, lesson = journal
    stranger = await create_user('teacher')
    editor = await create_user('teacher')
    admin = await create_user('admin')
    db_session.add(CourseEditor(course_id=course.course_id, user_id=editor.id, granted_by=owner.id))
    await db_session.commit()
    paths = ('students', 'sessions', 'grades', 'history', 'export?kind=grades', f'sessions/{lesson["id"]}/attendance')
    for path in paths:
        assert (await client.get(f'{base}/{path}', headers=student.headers)).status_code == 403
        assert (await client.get(f'{base}/{path}', headers=stranger.headers)).status_code == 403
        assert (await client.get(f'{base}/{path}')).status_code == 401
        for user in (editor, admin):
            assert (await client.get(f'{base}/{path}', headers=user.headers)).status_code == 200
    for user in (editor, admin):
        result = await client.put(f'{base}/sessions/{lesson["id"]}/attendance', headers=user.headers,
                                  json={'all_students_status': 'present'})
        assert result.status_code == 200, result.text
    await db_session.execute(delete(CourseEditor).where(CourseEditor.user_id == editor.id))
    await db_session.commit()
    assert (await client.get(f'{base}/history', headers=editor.headers)).status_code == 403
    user = await db_session.get(User, owner.id)
    user.role_id = await db_session.scalar(select(Role.id).where(Role.name == RoleType.student))
    await db_session.commit()
    assert (await client.get(f'{base}/grades', headers=owner.headers)).status_code == 403


async def test_soft_deleted_session_preserves_data_and_prevents_marking(journal, client):
    owner, student, _, base, lesson = journal
    await client.put(f'{base}/sessions/{lesson["id"]}/attendance', json={'all_students_status': 'present'}, headers=owner.headers)
    grade = await client.post(f'{base}/grades', json={'student_id': student.id, 'session_id': lesson['id'], 'value': 70}, headers=owner.headers)
    assert grade.status_code == 201
    assert (await client.delete(f'{base}/sessions/{lesson["id"]}', headers=owner.headers)).json()['deleted_at']
    assert (await client.get(f'{base}/sessions', headers=owner.headers)).json()['total'] == 0
    assert (await client.get(f'{base}/sessions?include_deleted=true', headers=owner.headers)).json()['total'] == 1
    report = (await client.get(f'{base}/sessions/{lesson["id"]}/attendance', headers=owner.headers)).json()
    assert report['items'][0]['status'] == 'present'
    assert (await client.get(f'{base}/grades', headers=owner.headers)).json()['total'] == 1
    assert (await client.put(f'{base}/sessions/{lesson["id"]}/attendance', json={'all_students_status': 'absent'}, headers=owner.headers)).status_code == 404
    assert (await client.post(f'{base}/grades', json={'student_id': student.id, 'session_id': lesson['id'], 'value': 70}, headers=owner.headers)).status_code == 404


async def test_unenrolled_students_remain_in_history_but_cannot_get_new_marks(journal, client, db_session):
    owner, student, course, base, lesson = journal
    await client.put(f'{base}/sessions/{lesson["id"]}/attendance', json={'all_students_status': 'present'}, headers=owner.headers)
    await db_session.execute(delete(CourseEnrollment).where(CourseEnrollment.course_id == course.course_id))
    await db_session.commit()
    report = (await client.get(f'{base}/sessions/{lesson["id"]}/attendance', headers=owner.headers)).json()
    assert report['items'][0]['status'] == 'present' and not report['items'][0]['is_enrolled']
    assert (await client.get(f'{base}/students', headers=owner.headers)).json()['total'] == 0
    assert (await client.put(f'{base}/sessions/{lesson["id"]}/attendance', json={'entries': [{'student_id': student.id, 'status': 'absent'}]}, headers=owner.headers)).status_code == 422
    assert (await client.post(f'{base}/grades', json={'student_id': student.id, 'value': 70}, headers=owner.headers)).status_code == 422


async def test_concurrent_bulk_edits_and_grade_edits_are_audited(journal, client, db_session):
    owner, student, _, base, lesson = journal
    results = await asyncio.gather(*[client.put(f'{base}/sessions/{lesson["id"]}/attendance',
        headers=owner.headers, json={'all_students_status': value}) for value in ('present', 'late')])
    assert all(result.status_code == 200 for result in results)
    assert await db_session.scalar(select(func.count()).select_from(JournalAttendance)) == 1
    created = (await client.post(f'{base}/grades', headers=owner.headers, json={'student_id': student.id, 'value': 0})).json()
    results = await asyncio.gather(*[client.patch(f'{base}/grades/{created["id"]}', headers=owner.headers,
                                                 json={'value': value}) for value in (40, 80)])
    assert all(result.status_code == 200 for result in results)
    history = (await client.get(f'{base}/history?entity_type=grade', headers=owner.headers)).json()['items']
    assert len(history) == 3
    assert history[0]['before'] == history[1]['after']


async def test_session_date_filters_and_pagination(journal, client):
    owner, _, _, base, _ = journal
    result = await client.get(f'{base}/sessions', headers=owner.headers,
        params={'starts_from': '2026-12-10T05:00:00Z', 'starts_before': '2026-12-10T05:00:01Z', 'page_size': 1})
    assert result.status_code == 200 and result.json()['total'] == 1, result.text
    assert (await client.get(f'{base}/sessions', headers=owner.headers,
        params={'starts_before': '2026-12-10T05:00:00Z'})).json()['total'] == 0
    assert (await client.get(f'{base}/sessions', headers=owner.headers,
        params={'starts_from': '2026-12-10T05:00:00'})).status_code == 422
    assert (await client.get(f'{base}/sessions', headers=owner.headers,
        params={'starts_from': '2027-01-01T00:00:00Z', 'starts_before': '2026-01-01T00:00:00Z'})).status_code == 422
    assert (await client.get(f'{base}/history?page_size=101', headers=owner.headers)).status_code == 422


async def test_csv_export_is_authorized_and_formula_safe(journal, client):
    owner, student, _, base, lesson = journal
    await client.patch(f'{base}/sessions/{lesson["id"]}', json={'topic': '=HYPERLINK("evil")'}, headers=owner.headers)
    await client.put(f'{base}/sessions/{lesson["id"]}/attendance', json={'all_students_status': 'late'}, headers=owner.headers)
    await client.post(f'{base}/grades', json={'student_id': student.id, 'session_id': lesson['id'], 'value': 90, 'comment': '  =1+1'}, headers=owner.headers)
    for kind in ('sessions', 'attendance', 'grades'):
        response = await client.get(f'{base}/export?kind={kind}', headers=owner.headers)
        assert response.status_code == 200
        assert response.content.startswith(b'\xef\xbb\xbf')
        rows = list(csv.DictReader(StringIO(response.text.lstrip('\ufeff'))))
        assert len(rows) == 1
        assert rows[0]['topic'].startswith("'=")
        if kind == 'grades': assert rows[0]['comment'].startswith("'  =")
        if kind == 'attendance': assert rows[0]['local_starts_at'] == '2026-12-10T10:00:00+05:00'
    assert (await client.get(f'{base}/export?kind=invalid', headers=owner.headers)).status_code == 422


async def test_database_rejects_invalid_status_score_and_cross_course(journal, db_session, create_course_with_material):
    owner, student, course, _, lesson = journal
    foreign_course = await create_course_with_material(owner)
    records = [JournalAttendance(session_id=lesson['id'], student_id=student.id, status='bad'),
               JournalGrade(course_id=course.course_id, student_id=student.id, value=101),
               JournalGrade(course_id=foreign_course.course_id, student_id=student.id, session_id=lesson['id'], value=80)]
    for record in records:
        db_session.add(record)
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()


async def test_course_deletion_cascades_entire_journal(journal, client, db_session):
    owner, student, course, base, lesson = journal
    await client.put(f'{base}/sessions/{lesson["id"]}/attendance', json={'all_students_status': 'present'}, headers=owner.headers)
    grade = await client.post(f'{base}/grades', json={'student_id': student.id, 'session_id': lesson['id'], 'value': 85}, headers=owner.headers)
    assert grade.status_code == 201
    deleted = await client.delete(f'/api/teacher/courses/{course.course_id}', headers=owner.headers)
    assert deleted.status_code == 200, deleted.text
    for model in (JournalSession, JournalAttendance, JournalGrade, JournalHistory):
        assert await db_session.scalar(select(func.count()).select_from(model)) == 0

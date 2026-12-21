from datetime import timedelta

import pytest
from sqlalchemy import func, select

from core.time_utils import utcnow
from models import (AIGeneration, CourseEditor, HomeworkAssignment, HomeworkSubmission, JournalAttendance,
                    JournalGrade, JournalSession, LessonProgress, MaterialVisit, Test as Quiz,
                    TestAttempt as Attempt, User)
from tests.test_comments import _enrolled_student_and_course
from tests.test_test_generation import fake_ai

ROOT = '/api/dashboards/'


@pytest.fixture
async def group(create_user, create_course_with_material, enroll_student):
    return await _enrolled_student_and_course(create_user, create_course_with_material, enroll_student)


async def dashboard(client, user, role, **params):
    result = await client.get(ROOT + role, headers=user.headers, params=params)
    assert result.status_code == 200, result.text
    return result.json()


async def test_basics_and_scopes(client, group, create_user):
    owner, student, course = group
    assert (await client.get(ROOT + 'teacher')).status_code == 401
    assert (await client.get(ROOT + 'teacher', headers=student.headers)).status_code == 403
    assert (await client.get(ROOT + 'organization', headers=owner.headers)).status_code == 403
    assert (await client.get(course.material_path, headers=student.headers)).status_code == 200
    teacher = await dashboard(client, owner, 'teacher')
    assert teacher['students'] == 1 and teacher['average_grade'] is None
    assert len(teacher['timeline']) == 30 and teacher['timeline'][-1]['active_students'] == 1
    personal = await dashboard(client, student, 'student', bucket='month')
    assert personal['progress_percent'] == 0 and len(personal['timeline']) == 12
    admin = await create_user('admin')
    org = await dashboard(client, admin, 'organization')
    assert org['students'] == org['teachers'] == org['courses'] == 1
    assert org['storage']['limit_bytes'] == 50 * 1024**3
    assert org['completion_percent'] == 0
    assert (await client.get(ROOT + 'student?bucket=hour', headers=student.headers)).status_code == 422


async def test_teacher_metrics_and_personal_grades(client, group, create_user, enroll_student, session_factory):
    owner, student, course = group
    peer = await create_user()
    await enroll_student(peer, owner, course.course_id)
    cid = course.course_id
    async with session_factory() as db:
        for person in (student, peer):
            (await db.get(User, person.id)).group_name = 'A'
        db.add(LessonProgress(user_id=student.id, lesson_id=course.material_id))
        past = JournalSession(course_id=cid, topic='Занятие', timezone='Asia/Yekaterinburg',
                              starts_at=utcnow()-timedelta(hours=1))
        db.add(past)
        await db.flush()
        for person, status, grade in [(student, 'late', 100), (peer, 'absent', 0)]:
            db.add(JournalAttendance(session_id=past.id, student_id=person.id, status=status))
            db.add(JournalGrade(course_id=cid, student_id=person.id, value=grade))
        db.add(JournalSession(course_id=cid, topic='Завтра', timezone='Asia/Yekaterinburg',
                              starts_at=utcnow()+timedelta(days=1)))
        await db.commit()
    data = await dashboard(client, owner, 'teacher', course_id=cid, bucket='week')
    assert data['average_grade'] == data['attendance_percent'] == data['progress_percent'] == 50
    assert data['groups'][0]['students'] == 2 and data['groups'][0]['average_grade'] == 50
    assert data['behind_count'] == 1 and data['behind'][0]['user_id'] == peer.id
    assert len(data['timeline']) == 12 and data['timeline'][-1]['average_grade'] == 50
    bins = data['grade_distribution']
    assert bins[0]['count'] == bins[-1]['count'] == 1
    personal = await dashboard(client, student, 'student')
    assert personal['progress_percent'] == personal['attendance_percent'] == personal['average_grade'] == 100
    assert personal['timeline'][-1]['average_grade'] == 100
    assert len(personal['upcoming_sessions']) == 1
    assert 'full_name' not in str(personal)


async def test_tasks_and_topics(client, group, session_factory, create_test_record):
    owner, student, course = group
    tid = await create_test_record(course)
    now = utcnow()
    async with session_factory() as db:
        quiz = await db.get(Quiz, tid)
        quiz.rules = {'closes_at': (now+timedelta(hours=1)).isoformat()}
        db.add(Attempt(test_id=tid, user_id=student.id, score=40, passed=False, finished_at=now))
        for offset in (-2, -1, 3):
            task = HomeworkAssignment(course_id=course.course_id, module_id=course.module_id,
                material_id=course.material_id, description='Решить', allowed_formats=['text'],
                deadline=now + timedelta(days=offset))
            db.add(task)
            await db.flush()
            if offset == -1:
                db.add(HomeworkSubmission(assignment_id=task.id, student_id=student.id, text_answer='Ответ'))
        await db.commit()
    staff = await dashboard(client, owner, 'teacher')
    assert staff['pending_count'] == staff['overdue_count'] == 1
    assert staff['pending'][0]['submission_id'] and staff['overdue'][0]['submission_id'] is None
    data = await dashboard(client, student, 'student')
    assert [item['kind'] for item in data['deadlines']] == ['test', 'homework']
    assert len(data['debts']) == 1 and data['topics'][0]['level'] == 'weak'
    async with session_factory() as db:
        db.add(Attempt(test_id=tid, user_id=student.id, score=90, passed=True,
                       attempt_number=2, finished_at=utcnow()))
        await db.commit()
    data = await dashboard(client, student, 'student')
    assert data['topics'][0]['level'] == 'strong' and data['topics'][0]['best_score_average'] == 90
    assert data['average_test_score'] == 65 and len(data['deadlines']) == 1


async def test_course_filter_editor_and_stops(client, group, create_user, session_factory):
    owner, student, course = group
    other = await create_user('teacher')
    cid = course.course_id
    for role in ('teacher', 'student'):
        assert (await client.get(ROOT + role, params={'course_id': cid}, headers=other.headers)).status_code == 404
    assert (await client.get(course.material_path, headers=other.headers)).status_code == 403
    for _ in range(2):
        assert (await client.get(course.material_path, headers=student.headers)).status_code == 200
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(MaterialVisit)) == 1
        visit = await db.scalar(select(MaterialVisit))
        visit.last_visit = utcnow()-timedelta(days=8)
        visit.day = visit.last_visit.date()
        db.add(CourseEditor(course_id=cid, user_id=other.id, granted_by=owner.id))
        await db.commit()
    data = await dashboard(client, other, 'teacher', course_id=cid)
    assert data['possible_stops'][0]['material_id'] == course.material_id
    async with session_factory() as db:
        db.add(LessonProgress(lesson_id=course.material_id, user_id=student.id))
        await db.commit()
    assert not (await dashboard(client, owner, 'teacher'))['possible_stops']


async def test_organization_metrics_and_isolation(client, group, create_user, session_factory,
                                                 create_course_with_material, enroll_student):
    owner, student, course = group
    admin = await create_user('admin')
    second = await create_course_with_material(owner)
    await enroll_student(student, owner, second.course_id)
    peer = await create_user()
    await enroll_student(peer, owner, second.course_id)
    async with session_factory() as db:
        db.add(LessonProgress(lesson_id=course.material_id, user_id=student.id))
        db.add(AIGeneration(tenant_id=1, kind='feedback'))
        await db.commit()
    org = await dashboard(client, admin, 'organization')
    assert org['completion_percent'] == 33.33 and org['popular_courses'][0]['course_id'] == second.course_id
    assert org['ai_usage']['feedback'] == 1
    assert (await dashboard(client, owner, 'teacher'))['students'] == 2
    other = await client.post('/api/admin/tenants', headers=admin.headers,
                              json=dict(name='Школа', hostname='analytics.example'))
    assert other.status_code == 201
    headers = {**admin.headers, 'Host': 'analytics.example'}
    data = (await client.get(ROOT + 'organization', headers=headers)).json()
    assert data['tenant_id'] == other.json()['id']
    assert data['completion_percent'] is None and data['courses'] == data['ai_usage']['feedback'] == 0
    assert data['storage']['limit_bytes'] == 5*1024**3
    assert data['students'] == data['teachers'] == 0


async def test_dashboard_schema_and_empty_courses(client, create_user):
    schema = (await client.get('/openapi.json')).json()
    for role in ('organization', 'teacher', 'student'):
        assert 'get' in schema['paths'][ROOT + role]
    empty = await dashboard(client, await create_user(), 'student')
    assert empty['progress_percent'] is None and not empty['courses']
    assert all(p['average_test_score'] is None for p in empty['timeline'])


async def test_exhausted_and_hidden_assessments(client, group, session_factory, create_test_record):
    _, student, course = group
    ids = [await create_test_record(course) for _ in range(3)]
    async with session_factory() as db:
        for i, tid in enumerate(ids):
            quiz = await db.get(Quiz, tid)
            quiz.rules = {'max_attempts': 1}
            if i == 1:
                quiz.status = 'draft'
            if i == 2:
                quiz.active = False
            db.add(Attempt(test_id=tid, user_id=student.id, score=30, passed=False, finished_at=utcnow()))
        await db.commit()
    data = await dashboard(client, student, 'student')
    assert [item['entity_id'] for item in data['debts']] == ids[:1]
    assert data['debts'][0]['exhausted'] and not data['deadlines']
    assert data['topics'][0]['tests'] == 1


async def test_ai_generation_counter(client, group, create_user, fake_ai):
    from tests.helpers import ai_test_payload
    owner, _, course = group
    admin = await create_user('admin')
    fake_ai(Exception('timeout'), ai_test_payload(num_questions=3))
    response = await client.post(course.generate_test_path, headers=owner.headers,
                                 json={'num_questions': 3, 'question_types': ['single', 'multiple']})
    assert response.status_code == 201, response.text
    data = await dashboard(client, admin, 'organization')
    assert data['ai_usage']['tests'] == 1

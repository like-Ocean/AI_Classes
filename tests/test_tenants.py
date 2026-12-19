from uuid import UUID
from models import File, Job
from tests.test_resumable_uploads import start
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.queue import PostgresQueue
    from worker.runtime import Worker


@requires_worker
async def test_two_domains_courses_files_jobs_and_roles(client, create_user, create_course_with_material, session_factory):
    admin = await create_user('admin')
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher)
    app = '/api/admin/tenants'
    other_host = {'Host': 'school.example'}
    second = await client.post(app, headers=admin.headers, json={'hostname': 'SCHOOL.Example', 'name': 'Школа'})
    assert second.status_code == 201, second.text
    tenant = second.json()['id']
    assert (await client.post(app, headers=admin.headers, json={'hostname': 'school.example', 'name': 'Other'})).status_code == 409
    assert (await client.get('/api/organization', headers={'Host': 'unknown.example', 'X-Forwarded-Host': 'localhost'})).status_code == 404
    assert (await client.get('/api/organization', headers=other_host)).json()['features'] == {'lecture_summaries': False, 'theme_versions': False}
    assert (await client.get('/api/users/profile', headers={**other_host, **teacher.headers})).status_code in (401, 403)

    async def member(role):
        result = await client.put(f'{app}/{tenant}/members/{teacher.id}', headers=admin.headers, json={'role': role})
        assert result.status_code == 200, result.text

    await member('student')
    headers = {**other_host, **teacher.headers}
    assert (await client.get('/api/users/profile', headers=headers)).status_code == 200
    assert (await client.post('/api/teacher/courses', headers=headers, json={'title':'Other', 'description':'Demo'})).status_code == 403
    assert (await client.get('/api/public/courses', headers=other_host)).json()['courses'] == []
    assert (await client.get(f'/api/public/courses/{course.course_id}', headers=other_host)).status_code == 404
    await member('teacher')
    assert (await client.post('/api/teacher/courses', headers=headers, json={'title':'School course','description':'Demo'})).status_code == 201
    assert (await client.get(f'/api/courses/{course.course_id}/journal/students', headers=headers)).status_code == 404
    file = await client.post('/api/teacher/files/upload', headers=headers, files={'file':('sample.txt',b'hello','text/plain')})
    assert file.status_code == 201, file.text
    fid = file.json()['id']
    assert (await client.get(f'/api/files/{fid}/download', headers=teacher.headers)).status_code == 404
    assert (await client.get(f'/api/files/{fid}/download', headers=headers)).content == b'hello'
    queued = await client.post(f'/api/jobs/files/{fid}/inspect', headers=headers)
    assert queued.status_code == 202, queued.text
    job_id = UUID(queued.json()['task_id'])
    queue = PostgresQueue(session_factory, 'tenant-test')
    await Worker(queue).execute(await queue.claim(('file.inspect',)))
    assert (await client.get(f'/api/jobs/{job_id}',headers=headers)).json()['status'] == 'done'
    assert (await client.get(f'/api/jobs/{job_id}',headers=teacher.headers)).status_code == 404
    async with session_factory() as db:
        assert (await db.get(File,fid)).tenant_id == (await db.get(Job,job_id)).tenant_id == tenant
    created_post = await client.post('/api/posts/', headers=admin.headers,
                                     json={'title': 'Private feed', 'body': 'Message', 'audience': 'global'})
    assert created_post.status_code == 201
    assert (await client.get(f"/api/posts/{created_post.json()['id']}", headers=headers)).status_code == 404
    assert (await client.get('/api/posts/', headers=headers)).json()['posts'] == []
    material = f'/courses/{course.course_id}/modules/{course.module_id}/materials/{course.material_id}'
    tests_url = '/api/test' + material + '/tests'
    quiz = await client.post(tests_url, headers=teacher.headers,
                             json={'title': 'Quiz', 'num_questions': 1, 'pass_threshold': 50})
    assert quiz.status_code == 201, quiz.text
    assert (await client.get(f"{tests_url}/{quiz.json()['id']}", headers=headers)).status_code == 404
    homework = await client.post('/api/teacher' + material + '/homework', headers=teacher.headers,
        json={'description': 'Assignment', 'allowed_formats': ['text'], 'deadline': '2099-01-01T10:00:00Z'})
    assert homework.status_code in (200, 201), homework.text
    assert (await client.get(course.material_path + '/homework', headers=headers)).status_code in (403, 404)
    assert (await client.get('/api/files/storage', headers=teacher.headers)).json()['used_bytes'] == 5
    pending = await start(client, teacher)
    assert (await client.get(pending + '/status', headers=headers)).status_code == 404
    denied = await client.post(f'/api/files/{fid}/summary', headers=headers)
    assert denied.status_code == 403, denied.text
    assert (await client.put(f'{app}/{tenant}/plan', headers=headers, json={'plan':'Pro'})).status_code == 403
    assert (await client.put(f'{app}/{tenant}/plan', headers=admin.headers, json={'plan':'Plus'})).status_code == 200
    assert (await client.get('/api/organization', headers=other_host)).json()['features']['lecture_summaries']
    assert (await client.get('/api/organization')).json()['plan'] == 'Pro'


async def test_student_enrollment_is_independent_of_teacher_role(client, create_user):
    admin = await create_user('admin')
    teacher = await create_user('teacher')
    created = await client.post('/api/admin/tenants', headers=admin.headers,
                                json={'name': 'Вторая школа', 'hostname': 'second.example'})
    assert created.status_code == 201
    tenant_id = created.json()['id']
    alias = await client.post(f'/api/admin/tenants/{tenant_id}/domains', headers=admin.headers,
                              json={'hostname': 'classes.example'})
    assert alias.status_code == 201
    assigned = await client.put(f'/api/admin/tenants/{tenant_id}/members/{teacher.id}', headers=admin.headers,
                                json={'role': 'student'})
    assert assigned.status_code == 200
    school_admin = {**admin.headers, 'Host': 'second.example'}
    school_student = {**teacher.headers, 'Host': 'CLASSES.EXAMPLE:8000'}
    profile = await client.get('/api/users/profile', headers=school_student)
    home_profile = await client.get('/api/users/profile', headers=teacher.headers)
    assert profile.json()['id'] == home_profile.json()['id'] == teacher.id
    assert profile.json()['role_id'] != home_profile.json()['role_id']
    new_course = await client.post('/api/teacher/courses', headers=school_admin,
                                  json={'title': 'Лаборатория', 'description': 'Практика'})
    assert new_course.status_code == 201
    course_id = new_course.json()['id']
    draft = (await client.get(f'/api/courses/{course_id}/draft', headers=school_admin)).json()
    draft['content']['modules'] = [{'title': 'Module', 'position': 1, 'materials': [
        {'title': 'Lesson', 'position': 1, 'type': 'text', 'text_content': 'Learning content'}]}]
    saved = await client.put(f'/api/courses/{course_id}/draft', headers=school_admin,
                             json={'expected_revision': draft['revision'], 'content': draft['content']})
    assert saved.status_code == 200
    published = await client.post(f'/api/courses/{course_id}/versions/publish', headers=school_admin,
                                  json={'expected_revision': saved.json()['revision']})
    assert published.status_code == 201, published.text
    application = await client.post(f'/api/students/courses/{course_id}/apply', headers=school_student)
    assert application.status_code == 201
    approved = await client.post(f"/api/teacher/applications/{application.json()['id']}/approve", headers=school_admin)
    assert approved.status_code == 200
    assert (await client.get(f'/api/students/my-courses/{course_id}', headers=school_student)).status_code == 200
    assert (await client.get(f'/api/public/courses/{course_id}', headers=teacher.headers)).status_code == 404

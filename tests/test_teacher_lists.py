from sqlalchemy import update
from models import User


async def test_module_tests_paginate_without_losing_total(client, create_user, create_course_with_material):
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher)
    url = f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}/tests'
    empty = await client.get(url, headers=teacher.headers)
    assert empty.status_code == 200, empty.text
    assert empty.json() == {'tests': [], 'total': 0, 'page': 1, 'page_size': 20, 'total_pages': 0}
    ids = []
    for index in range(3):
        material_id = course.material_id
        if index:
            material = await client.post(
                f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}/materials',
                headers=teacher.headers,
                json={'title': f'Material {index}', 'type': 'text', 'position': index + 1, 'text_content': 'Text'},
            )
            assert material.status_code == 201, material.text
            material_id = material.json()['id']
        create = f'/api/test/courses/{course.course_id}/modules/{course.module_id}/materials/{material_id}/tests'
        response = await client.post(create, headers=teacher.headers,
                                     json={'title': f'Test {index}', 'num_questions': 1, 'pass_threshold': 70})
        assert response.status_code == 201, response.text
        ids.append(response.json()['id'])
    for page, expected_ids in [(1, ids[:2]), (2, ids[2:]), (3, [])]:
        response = await client.get(url, headers=teacher.headers, params={'page': page, 'page_size': 2})
        assert response.status_code == 200, response.text
        data = response.json()
        assert [item['id'] for item in data['tests']] == expected_ids
        assert (data['total'], data['page'], data['page_size'], data['total_pages']) == (3, page, 2, 2)
    for params in [{'page': 0}, {'page_size': 0}, {'page_size': 101}]:
        assert (await client.get(url, headers=teacher.headers, params=params)).status_code == 422
    student = await create_user('student')
    assert (await client.get(url, headers=student.headers)).status_code == 403


async def test_enrolled_students_search_by_name_and_email(client, create_user, create_course_with_material,
                                                          enroll_student, session_factory):
    teacher = await create_user('teacher')
    student = await create_user('student', first_name='Иван', last_name='Петров', email='ivan.petrov@example.com')
    other = await create_user('student', first_name='Ольга', last_name='Сидорова')
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    await enroll_student(other, teacher, course.course_id)
    async with session_factory() as db:
        await db.execute(update(User).where(User.id == student.id).values(patronymic='Иванович'))
        await db.commit()
    url = f'/api/teacher/courses/{course.course_id}/students'
    for term in ['Иван', 'петров', 'Иванович', 'Петров Иван Иванович', 'ivan.petrov@example.com', ' Петров ']:
        response = await client.get(url, headers=teacher.headers, params={'search': term})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data['total'] == 1, (term, data)
        assert [item['user']['id'] for item in data['students']] == [student.id]
    missing = await client.get(url, headers=teacher.headers, params={'search': 'NobodyMatches'})
    assert missing.status_code == 200, missing.text
    assert missing.json()['students'] == [] and missing.json()['total'] == 0
    all_students = await client.get(url, headers=teacher.headers)
    assert all_students.status_code == 200 and all_students.json()['total'] == 2

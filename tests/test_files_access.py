from datetime import datetime, timedelta, timezone

from models import (
    CourseEditor,
    HomeworkAssignment,
    HomeworkSubmission,
    HomeworkSubmissionFile,
    MaterialFile,
)


def _download(client, file_id, user=None):
    headers = user.headers if user else {}
    return client.get(f"/api/files/{file_id}/download", headers=headers)


async def _material_file(db_session, make_file, course, content=b"material-bytes"):
    file = await make_file(content)
    db_session.add(MaterialFile(material_id=course.material_id, file_id=file.id))
    await db_session.commit()
    return file


async def _homework_file(db_session, make_file, course, author, content=b"homework-bytes"):
    assignment = HomeworkAssignment(
        course_id=course.course_id,
        module_id=course.module_id,
        material_id=course.material_id,
        created_by=course.teacher.id,
        description="Solve the task",
        allowed_formats=["files"],
        deadline=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db_session.add(assignment)
    await db_session.flush()
    submission = HomeworkSubmission(assignment_id=assignment.id, student_id=author.id)
    db_session.add(submission)
    await db_session.flush()
    file = await make_file(content)
    db_session.add(HomeworkSubmissionFile(submission_id=submission.id, file_id=file.id))
    await db_session.commit()
    return file


async def test_material_file_requires_authentication(
    client, db_session, make_file, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    course = await create_course_with_material(teacher)
    file = await _material_file(db_session, make_file, course)

    response = await _download(client, file.id)

    assert response.status_code == 401


async def test_material_file_not_enrolled_student_gets_403(
    client, db_session, make_file, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    outsider = await create_user("student")
    course = await create_course_with_material(teacher)
    file = await _material_file(db_session, make_file, course)

    response = await _download(client, file.id, outsider)

    assert response.status_code == 403


async def test_material_file_enrolled_student_downloads_content(
    client, db_session, make_file, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    file = await _material_file(db_session, make_file, course, b"lecture-notes")

    response = await _download(client, file.id, student)

    assert response.status_code == 200
    assert response.content == b"lecture-notes"


async def test_material_file_course_owner_and_admin_have_access(
    client, db_session, make_file, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    admin = await create_user("admin")
    foreign_teacher = await create_user("teacher")
    course = await create_course_with_material(teacher)
    file = await _material_file(db_session, make_file, course)

    assert (await _download(client, file.id, teacher)).status_code == 200
    assert (await _download(client, file.id, admin)).status_code == 200
    assert (await _download(client, file.id, foreign_teacher)).status_code == 403


async def test_material_file_missing_on_disk_returns_404(
    client, db_session, make_file, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    course = await create_course_with_material(teacher)
    file = await make_file(write_on_disk=False)
    db_session.add(MaterialFile(material_id=course.material_id, file_id=file.id))
    await db_session.commit()

    response = await _download(client, file.id, teacher)

    assert response.status_code == 404


async def test_unknown_file_returns_404(client, create_user):
    admin = await create_user("admin")

    response = await _download(client, 424242, admin)

    assert response.status_code == 404


async def test_homework_file_other_student_gets_403(
    client, db_session, make_file, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    author = await create_user("student")
    other = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(author, teacher, course.course_id)
    await enroll_student(other, teacher, course.course_id)
    file = await _homework_file(db_session, make_file, course, author)

    response = await _download(client, file.id, other)

    assert response.status_code == 403


async def test_homework_file_author_downloads_content(
    client, db_session, make_file, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    author = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(author, teacher, course.course_id)
    file = await _homework_file(db_session, make_file, course, author, b"my-solution")

    response = await _download(client, file.id, author)

    assert response.status_code == 200
    assert response.content == b"my-solution"


async def test_homework_file_creator_and_editor_have_access(
    client, db_session, make_file, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    editor = await create_user("teacher")
    unrelated_teacher = await create_user("teacher")
    author = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(author, teacher, course.course_id)
    db_session.add(CourseEditor(
        course_id=course.course_id, user_id=editor.id, granted_by=teacher.id
    ))
    await db_session.commit()
    file = await _homework_file(db_session, make_file, course, author)

    assert (await _download(client, file.id, teacher)).status_code == 200
    assert (await _download(client, file.id, editor)).status_code == 200
    assert (await _download(client, file.id, unrelated_teacher)).status_code == 403


async def test_admin_can_download_any_file(
    client, db_session, make_file, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    admin = await create_user("admin")
    author = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(author, teacher, course.course_id)
    material_file = await _material_file(db_session, make_file, course)
    homework_file = await _homework_file(db_session, make_file, course, author)

    assert (await _download(client, material_file.id, admin)).status_code == 200
    assert (await _download(client, homework_file.id, admin)).status_code == 200


async def test_orphan_file_is_available_only_to_admin(
    client, make_file, create_user
):
    admin = await create_user("admin")
    teacher = await create_user("teacher")
    student = await create_user("student")
    orphan = await make_file(b"orphan")

    assert (await _download(client, orphan.id, admin)).status_code == 200
    assert (await _download(client, orphan.id, teacher)).status_code == 403
    assert (await _download(client, orphan.id, student)).status_code == 403


async def test_cannot_attach_foreign_material_or_homework(
    client, db_session, make_file, create_user, create_course_with_material
):
    owner = await create_user('teacher')
    stranger = await create_user('teacher')
    student = await create_user('student')
    source = await create_course_with_material(owner)
    target = await create_course_with_material(stranger)
    material_file = await _material_file(db_session, make_file, source)
    homework_file = await _homework_file(db_session, make_file, source, student)
    url = f'/api/teacher/courses/{target.course_id}/modules/{target.module_id}/materials/{target.material_id}/files'
    for file in (material_file, homework_file):
        response = await client.post(url, json=[file.id], headers=stranger.headers)
        assert response.status_code == 403, response.text


async def test_upload_owner_can_attach_and_download_new_file(
    client, create_user, create_course_with_material
):
    teacher = await create_user('teacher')
    other = await create_user('teacher')
    course = await create_course_with_material(teacher)
    uploaded = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                                 files={'file': ('notes.txt', b'private notes', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()['id']
    assert (await _download(client, file_id, teacher)).status_code == 200
    assert (await _download(client, file_id, other)).status_code == 403
    url = f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}/materials/{course.material_id}/files'
    attached = await client.post(url, json=[file_id], headers=teacher.headers)
    assert attached.status_code == 200, attached.text


async def test_identical_uploads_do_not_share_ownership(client, create_user):
    first = await create_user('teacher')
    second = await create_user('teacher')
    results = []
    for user in (first, second):
        response = await client.post('/api/teacher/files/upload', headers=user.headers,
                                    files={'file': ('notes.txt', b'same bytes', 'text/plain')})
        assert response.status_code == 201, response.text
        results.append(response.json()['id'])
    assert results[0] != results[1]
    assert (await _download(client, results[0], second)).status_code == 403


import pytest


@pytest.mark.parametrize('mime', ['application/pdf', 'video/mp4'])
async def test_private_file_range_requests(
    mime, client, db_session, make_file, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user('teacher')
    student = await create_user('student')
    outsider = await create_user('student')
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    file = await _material_file(db_session, make_file, course, b'0123456789')
    file.mime_type = mime
    await db_session.commit()
    url = f'/api/files/{file.id}/download'
    response = await client.get(url, headers={**student.headers, 'Range': 'bytes=2-5'})
    assert response.status_code == 206
    assert response.content == b'2345'
    assert response.headers['cache-control'] == 'private, no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['content-range'] == 'bytes 2-5/10'
    assert response.headers['content-type'] == mime
    assert (await client.get(url, headers={**student.headers, 'Range': 'bytes=20-30'})).status_code == 416
    assert (await client.get(url, headers={**outsider.headers, 'Range': 'bytes=0-1'})).status_code == 403
    assert (await client.get(url, headers={'Range': 'bytes=0-1'})).status_code == 401

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from models import CourseApplication, CourseEnrollment
from models.common import ApplicationStatus


async def test_approve_application_creates_enrollment(
    client, db_session, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)

    applied = await client.post(
        f"/api/students/courses/{course.course_id}/apply", headers=student.headers
    )
    assert applied.status_code == 201, applied.text

    approved = await client.post(
        f"/api/teacher/applications/{applied.json()['id']}/approve",
        headers=teacher.headers,
    )

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    enrollment = await db_session.scalar(
        select(CourseEnrollment).where(
            CourseEnrollment.user_id == student.id,
            CourseEnrollment.course_id == course.course_id,
        )
    )
    assert enrollment is not None


async def test_repeated_approve_returns_400_and_keeps_single_enrollment(
    client, db_session, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)
    application_id = await enroll_student(student, teacher, course.course_id)

    again = await client.post(
        f"/api/teacher/applications/{application_id}/approve", headers=teacher.headers
    )

    assert again.status_code == 400
    count = await db_session.scalar(
        select(func.count(CourseEnrollment.id)).where(
            CourseEnrollment.user_id == student.id
        )
    )
    assert count == 1


async def test_duplicate_enrollment_violates_unique_constraint(
    db_session, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)

    db_session.add(CourseEnrollment(user_id=student.id, course_id=course.course_id))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_enrolled_student_cannot_apply_again(
    client, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)

    response = await client.post(
        f"/api/students/courses/{course.course_id}/apply", headers=student.headers
    )

    assert response.status_code == 400


async def test_foreign_teacher_cannot_approve_application(
    client, db_session, create_user, create_course_with_material
):
    owner = await create_user("teacher")
    stranger = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(owner)
    applied = await client.post(
        f"/api/students/courses/{course.course_id}/apply", headers=student.headers
    )
    application_id = applied.json()["id"]

    response = await client.post(
        f"/api/teacher/applications/{application_id}/approve", headers=stranger.headers
    )

    assert response.status_code == 403
    application = await db_session.get(CourseApplication, application_id)
    assert application.status == ApplicationStatus.pending


async def test_rejected_application_does_not_enroll(
    client, db_session, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)
    applied = await client.post(
        f"/api/students/courses/{course.course_id}/apply", headers=student.headers
    )
    application_id = applied.json()["id"]

    rejected = await client.post(
        f"/api/teacher/applications/{application_id}/reject", headers=teacher.headers
    )
    approve_after = await client.post(
        f"/api/teacher/applications/{application_id}/approve", headers=teacher.headers
    )

    assert rejected.status_code == 200
    assert approve_after.status_code == 400
    count = await db_session.scalar(select(func.count(CourseEnrollment.id)))
    assert count == 0

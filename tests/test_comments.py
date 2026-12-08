import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from models import Comment, CommentReaction


async def _enrolled_student_and_course(
    create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    return teacher, student, course


async def _create_material_comment(client, course, student, content="Great lesson"):
    response = await client.post(
        f"{course.material_path}/comments",
        json={"content": content},
        headers=student.headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_comment_on_material_is_bound_to_material_only(
    client, db_session, create_user, create_course_with_material, enroll_student
):
    _, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )

    body = await _create_material_comment(client, course, student)

    comment = await db_session.get(Comment, body["id"])
    assert comment.material_id == course.material_id
    assert comment.test_id is None
    listing = await client.get(f"{course.material_path}/comments", headers=student.headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1


async def test_comment_on_test_is_bound_to_test_only(
    client, db_session, create_user, create_course_with_material,
    enroll_student, create_test_record
):
    _, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )
    test_id = await create_test_record(course)

    response = await client.post(
        f"{course.material_path}/tests/{test_id}/comments",
        json={"content": "Question about the test", "is_anonymous": True},
        headers=student.headers,
    )

    assert response.status_code == 201, response.text
    assert response.json()["author_name"] == "Аноним"
    comment = await db_session.get(Comment, response.json()["id"])
    assert comment.test_id == test_id
    assert comment.material_id is None


async def test_comment_requires_exactly_one_target(
    db_session, create_user, create_course_with_material, create_test_record
):
    teacher = await create_user("teacher")
    course = await create_course_with_material(teacher)
    test_id = await create_test_record(course)

    db_session.add(Comment(
        user_id=teacher.id, material_id=course.material_id, test_id=test_id, content="both"
    ))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    db_session.add(Comment(user_id=teacher.id, content="none"))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_not_enrolled_student_cannot_comment(
    client, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    outsider = await create_user("student")
    course = await create_course_with_material(teacher)

    response = await client.post(
        f"{course.material_path}/comments",
        json={"content": "Hello"},
        headers=outsider.headers,
    )

    assert response.status_code == 403


async def test_reaction_like_to_dislike_to_removed(
    client, db_session, create_user, create_course_with_material, enroll_student
):
    _, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )
    comment_id = (await _create_material_comment(client, course, student))["id"]
    url = f"/api/students/comments/{comment_id}/reaction"

    liked = await client.post(url, json={"is_like": True}, headers=student.headers)
    assert liked.status_code == 200, liked.text
    assert liked.json()["likes_count"] == 1
    assert liked.json()["dislikes_count"] == 0
    assert liked.json()["my_reaction"] == "like"

    disliked = await client.post(url, json={"is_like": False}, headers=student.headers)
    assert disliked.json()["likes_count"] == 0
    assert disliked.json()["dislikes_count"] == 1
    assert disliked.json()["my_reaction"] == "dislike"

    removed = await client.post(url, json={"is_like": False}, headers=student.headers)
    assert removed.json()["likes_count"] == 0
    assert removed.json()["dislikes_count"] == 0
    assert removed.json()["my_reaction"] is None

    rows = await db_session.scalar(
        select(func.count(CommentReaction.id)).where(CommentReaction.comment_id == comment_id)
    )
    assert rows == 0


async def test_repeated_reaction_never_duplicates_rows(
    client, db_session, create_user, create_course_with_material, enroll_student
):
    _, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )
    comment_id = (await _create_material_comment(client, course, student))["id"]
    url = f"/api/students/comments/{comment_id}/reaction"

    for _ in range(4):
        response = await client.post(url, json={"is_like": True}, headers=student.headers)
        assert response.status_code == 200
        rows = await db_session.scalar(
            select(func.count(CommentReaction.id)).where(
                CommentReaction.comment_id == comment_id,
                CommentReaction.user_id == student.id,
            )
        )
        assert rows <= 1


async def test_duplicate_reaction_row_violates_unique_constraint(
    client, db_session, create_user, create_course_with_material, enroll_student
):
    _, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )
    comment_id = (await _create_material_comment(client, course, student))["id"]

    db_session.add(CommentReaction(comment_id=comment_id, user_id=student.id, is_like=True))
    await db_session.commit()
    db_session.add(CommentReaction(comment_id=comment_id, user_id=student.id, is_like=False))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_reactions_from_different_users_are_counted_separately(
    client, create_user, create_course_with_material, enroll_student
):
    teacher, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )
    comment_id = (await _create_material_comment(client, course, student))["id"]
    url = f"/api/students/comments/{comment_id}/reaction"

    await client.post(url, json={"is_like": True}, headers=student.headers)
    response = await client.post(url, json={"is_like": True}, headers=teacher.headers)

    assert response.json()["likes_count"] == 2
    assert response.json()["my_reaction"] == "like"


async def test_student_cannot_delete_comment(
    client, db_session, create_user, create_course_with_material, enroll_student
):
    _, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )
    comment_id = (await _create_material_comment(client, course, student))["id"]

    response = await client.delete(f"/api/students/comments/{comment_id}", headers=student.headers)

    assert response.status_code == 403
    assert await db_session.get(Comment, comment_id) is not None


@pytest.mark.parametrize("role", ["teacher", "admin"])
async def test_teacher_or_admin_can_delete_comment(
    role, client, db_session, create_user, create_course_with_material, enroll_student
):
    teacher, student, course = await _enrolled_student_and_course(
        create_user, create_course_with_material, enroll_student
    )
    deleter = teacher if role == "teacher" else await create_user("admin")
    comment_id = (await _create_material_comment(client, course, student))["id"]

    response = await client.delete(f"/api/students/comments/{comment_id}", headers=deleter.headers)

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert await db_session.get(Comment, comment_id) is None

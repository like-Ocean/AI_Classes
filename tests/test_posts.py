import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from models import CourseEditor, Post, Role, User
from models.common import RoleType


async def _create_post(client, user, *, audience="global", course_id=None, title="Title", body="Body"):
    payload = {"title": title, "body": body, "audience": audience}
    if course_id is not None:
        payload["course_id"] = course_id
    return await client.post("/api/posts/", json=payload, headers=user.headers)


async def _feed_ids(client, user, **params):
    response = await client.get("/api/posts/", params=params, headers=user.headers)
    assert response.status_code == 200, response.text
    return [post["id"] for post in response.json()["posts"]]


async def test_admin_global_post_visible_to_student(client, create_user):
    admin = await create_user("admin")
    student = await create_user("student")

    created = await _create_post(client, admin, title="Welcome")

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["audience"] == "global"
    assert body["course_id"] is None
    assert body["author_id"] == admin.id
    assert body["author_name"]
    assert body["id"] in await _feed_ids(client, student)
    fetched = await client.get(f"/api/posts/{body['id']}", headers=student.headers)
    assert fetched.status_code == 200
    assert fetched.json()["title"] == "Welcome"


async def test_teacher_course_post_visible_only_to_enrolled_students(
    client, create_user, create_course_with_material, enroll_student
):
    teacher = await create_user("teacher")
    enrolled = await create_user("student")
    outsider = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(enrolled, teacher, course.course_id)

    created = await _create_post(client, teacher, audience="course", course_id=course.course_id)

    assert created.status_code == 201, created.text
    post_id = created.json()["id"]
    assert created.json()["course_id"] == course.course_id
    assert post_id in await _feed_ids(client, enrolled)
    assert (await client.get(f"/api/posts/{post_id}", headers=enrolled.headers)).status_code == 200
    assert post_id not in await _feed_ids(client, outsider)
    assert (await client.get(f"/api/posts/{post_id}", headers=outsider.headers)).status_code == 404


async def test_teacher_cannot_create_global_post(client, create_user):
    teacher = await create_user("teacher")

    response = await _create_post(client, teacher, audience="global")

    assert response.status_code == 403


async def test_teacher_cannot_post_in_foreign_course(
    client, create_user, create_course_with_material
):
    owner = await create_user("teacher")
    other = await create_user("teacher")
    course = await create_course_with_material(owner)

    response = await _create_post(client, other, audience="course", course_id=course.course_id)

    assert response.status_code == 403


async def test_student_cannot_create_post(client, create_user):
    student = await create_user("student")

    response = await _create_post(client, student)

    assert response.status_code == 403


async def test_course_audience_requires_course_id(client, create_user):
    admin = await create_user("admin")

    response = await _create_post(client, admin, audience="course")

    assert response.status_code == 422


async def test_global_audience_rejects_course_id(client, create_user):
    admin = await create_user("admin")

    response = await _create_post(client, admin, audience="global", course_id=1)

    assert response.status_code == 422


async def test_update_permissions(client, create_user):
    admin = await create_user("admin")
    other_admin = await create_user("admin")
    student = await create_user("student")
    post_id = (await _create_post(client, admin, title="Old")).json()["id"]

    forbidden = await client.patch(
        f"/api/posts/{post_id}", json={"title": "Hacked"}, headers=student.headers
    )
    by_author = await client.patch(
        f"/api/posts/{post_id}", json={"title": "By author"}, headers=admin.headers
    )
    by_admin = await client.patch(
        f"/api/posts/{post_id}", json={"body": "By admin"}, headers=other_admin.headers
    )
    empty = await client.patch(f"/api/posts/{post_id}", json={}, headers=admin.headers)

    assert forbidden.status_code == 403
    assert by_author.status_code == 200
    assert by_author.json()["title"] == "By author"
    assert by_admin.status_code == 200
    assert by_admin.json()["body"] == "By admin"
    assert by_admin.json()["title"] == "By author"
    assert empty.status_code == 422


async def test_course_staff_can_update_and_delete_course_post(
    client, create_user, create_course_with_material
):
    teacher = await create_user("teacher")
    admin = await create_user("admin")
    course = await create_course_with_material(teacher)
    post_id = (
        await _create_post(client, admin, audience="course", course_id=course.course_id)
    ).json()["id"]

    updated = await client.patch(
        f"/api/posts/{post_id}", json={"title": "Edited"}, headers=teacher.headers
    )
    deleted = await client.delete(f"/api/posts/{post_id}", headers=teacher.headers)

    assert updated.status_code == 200
    assert deleted.status_code == 200


async def test_delete_by_author_removes_post(client, create_user):
    admin = await create_user("admin")
    student = await create_user("student")
    post_id = (await _create_post(client, admin)).json()["id"]

    by_student = await client.delete(f"/api/posts/{post_id}", headers=student.headers)
    deleted = await client.delete(f"/api/posts/{post_id}", headers=admin.headers)
    fetched = await client.get(f"/api/posts/{post_id}", headers=admin.headers)

    assert by_student.status_code == 403
    assert deleted.status_code == 200
    assert deleted.json()["message"]
    assert fetched.status_code == 404


async def test_student_feed_contains_only_global_and_own_courses(
    client, create_user, create_course_with_material, enroll_student
):
    admin = await create_user("admin")
    teacher = await create_user("teacher")
    other_teacher = await create_user("teacher")
    student = await create_user("student")
    own_course = await create_course_with_material(teacher, title="Own")
    foreign_course = await create_course_with_material(other_teacher, title="Foreign")
    await enroll_student(student, teacher, own_course.course_id)

    global_id = (await _create_post(client, admin)).json()["id"]
    own_id = (
        await _create_post(client, teacher, audience="course", course_id=own_course.course_id)
    ).json()["id"]
    foreign_id = (
        await _create_post(client, other_teacher, audience="course", course_id=foreign_course.course_id)
    ).json()["id"]

    feed = await _feed_ids(client, student)
    assert feed == [own_id, global_id]
    assert foreign_id not in feed
    assert await _feed_ids(client, student, audience="global") == [global_id]
    assert await _feed_ids(client, student, course_id=own_course.course_id) == [own_id]
    assert await _feed_ids(client, student, course_id=foreign_course.course_id) == []
    assert set(await _feed_ids(client, admin)) == {global_id, own_id, foreign_id}


async def test_feed_search_matches_title_and_body(client, create_user):
    admin = await create_user("admin")
    student = await create_user("student")
    in_title = (await _create_post(client, admin, title="Zebra exam", body="Nothing")).json()["id"]
    in_body = (await _create_post(client, admin, title="Notice", body="Bring a zebra")).json()["id"]
    other = (await _create_post(client, admin, title="Holiday", body="Rest")).json()["id"]

    found = await _feed_ids(client, student, q="ZEBRA")

    assert set(found) == {in_title, in_body}
    assert other not in found
    assert await _feed_ids(client, student, q="missing-text") == []
    assert set(await _feed_ids(client, student, q="  ")) == {in_title, in_body, other}


async def test_feed_search_escapes_like_wildcards(client, create_user):
    admin = await create_user("admin")
    percent_id = (await _create_post(client, admin, title="Discount 50% off")).json()["id"]
    await _create_post(client, admin, title="Discount 500 off")
    underscore_id = (await _create_post(client, admin, title="file_name rules")).json()["id"]
    await _create_post(client, admin, title="fileXname rules")

    assert await _feed_ids(client, admin, q="50%") == [percent_id]
    assert await _feed_ids(client, admin, q="file_name") == [underscore_id]


async def test_feed_sorting_by_title_and_created_at(client, create_user):
    admin = await create_user("admin")
    bravo = (await _create_post(client, admin, title="Bravo")).json()["id"]
    alpha = (await _create_post(client, admin, title="Alpha")).json()["id"]
    charlie = (await _create_post(client, admin, title="Charlie")).json()["id"]

    assert await _feed_ids(client, admin, sort_by="title", order="asc") == [alpha, bravo, charlie]
    assert await _feed_ids(client, admin, sort_by="title", order="desc") == [charlie, bravo, alpha]
    assert await _feed_ids(client, admin, sort_by="created_at", order="desc") == [charlie, alpha, bravo]
    assert await _feed_ids(client, admin, sort_by="created_at", order="asc") == [bravo, alpha, charlie]
    assert await _feed_ids(client, admin) == [charlie, alpha, bravo]


async def test_feed_search_combines_with_sorting_and_pagination(client, create_user):
    admin = await create_user("admin")
    first = (await _create_post(client, admin, title="News B")).json()["id"]
    second = (await _create_post(client, admin, title="News A")).json()["id"]
    await _create_post(client, admin, title="Other")

    response = await client.get(
        "/api/posts/",
        params={"q": "news", "sort_by": "title", "order": "asc", "page": 1, "page_size": 1},
        headers=admin.headers,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert data["total_pages"] == 2
    assert [post["id"] for post in data["posts"]] == [second]
    assert first not in [post["id"] for post in data["posts"]]


async def test_feed_rejects_invalid_sort_params(client, create_user):
    admin = await create_user("admin")

    bad_sort = await client.get("/api/posts/", params={"sort_by": "body"}, headers=admin.headers)
    bad_order = await client.get("/api/posts/", params={"order": "sideways"}, headers=admin.headers)

    assert bad_sort.status_code == 422
    assert bad_order.status_code == 422


@pytest.mark.parametrize('new_role', ['teacher', 'student'])
async def test_demoted_admin_cannot_manage_own_global_post(
    client, create_user, db_session, new_role
):
    author = await create_user('admin')
    post_id = (await _create_post(client, author)).json()['id']
    user = await db_session.get(User, author.id)
    user.role_id = await db_session.scalar(select(Role.id).where(Role.name == RoleType(new_role)))
    await db_session.commit()

    assert (await client.patch(f'/api/posts/{post_id}', json={'title': 'Changed'}, headers=author.headers)).status_code == 403
    assert (await client.delete(f'/api/posts/{post_id}', headers=author.headers)).status_code == 403
    assert (await client.get(f'/api/posts/{post_id}', headers=author.headers)).json()['title'] == 'Title'


async def test_removed_editor_cannot_manage_own_course_post(
    client, create_user, create_course_with_material, db_session
):
    owner = await create_user('teacher')
    editor = await create_user('teacher')
    course = await create_course_with_material(owner)
    db_session.add(CourseEditor(course_id=course.course_id, user_id=editor.id, granted_by=owner.id))
    await db_session.commit()
    created = await _create_post(client, editor, audience='course', course_id=course.course_id)
    assert created.status_code == 201, created.text
    post_id = created.json()['id']
    await db_session.execute(delete(CourseEditor).where(CourseEditor.user_id == editor.id))
    await db_session.commit()

    assert (await client.patch(f'/api/posts/{post_id}', json={'title': 'Changed'}, headers=editor.headers)).status_code == 404
    assert (await client.delete(f'/api/posts/{post_id}', headers=editor.headers)).status_code == 404
    # The current course owner retains editorial access.
    assert (await client.patch(f'/api/posts/{post_id}', json={'title': 'Owner edit'}, headers=owner.headers)).status_code == 200


async def test_demoted_course_owner_cannot_manage_post(
    client, create_user, create_course_with_material, db_session
):
    author = await create_user('teacher')
    course = await create_course_with_material(author)
    post_id = (await _create_post(client, author, audience='course', course_id=course.course_id)).json()['id']
    user = await db_session.get(User, author.id)
    user.role_id = await db_session.scalar(select(Role.id).where(Role.name == RoleType.student))
    await db_session.commit()
    assert (await client.patch(f'/api/posts/{post_id}', json={'title': 'Changed'}, headers=author.headers)).status_code == 404
    assert (await client.delete(f'/api/posts/{post_id}', headers=author.headers)).status_code == 404


async def test_deleting_course_removes_course_posts_only(
    client, create_user, create_course_with_material, db_session
):
    admin = await create_user('admin')
    owner = await create_user('teacher')
    course = await create_course_with_material(owner)
    course_post = (await _create_post(client, owner, audience='course', course_id=course.course_id)).json()['id']
    global_post = (await _create_post(client, admin)).json()['id']
    response = await client.delete(f'/api/teacher/courses/{course.course_id}', headers=owner.headers)
    assert response.status_code == 200, response.text
    assert await db_session.get(Post, course_post) is None
    assert await db_session.get(Post, global_post) is not None


@pytest.mark.parametrize('audience', ['global', 'course'])
async def test_database_rejects_inconsistent_post_audience(
    create_user, create_course_with_material, db_session, audience
):
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher)
    db_session.add(Post(title='Invalid', body='Invalid', audience_type=audience,
                        course_id=course.course_id if audience == 'global' else None))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

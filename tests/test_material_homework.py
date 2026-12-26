import pytest


@pytest.mark.parametrize("count, expected", [(0, False), (1, True), (2, True)])
@pytest.mark.parametrize("view", ["student_module", "student_material", "teacher_material"])
async def test_has_homework_is_boolean(
    client, create_user, create_course_with_material, enroll_student, count, expected, view
):
    teacher = await create_user("teacher")
    student = await create_user("student")
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)

    module = f"{course.course_id}/modules/{course.module_id}"
    teacher_material = f"/api/teacher/courses/{module}/materials/{course.material_id}"
    for index in range(count):
        created = await client.post(
            f"{teacher_material}/homework",
            headers=teacher.headers,
            json={
                "description": f"Assignment {index + 1}",
                "allowed_formats": ["text"],
                "deadline": "2099-01-01T10:00:00Z",
            },
        )
        assert created.status_code == 201, created.text

    path, user = {
        "student_module": (f"/api/students/my-courses/{module}", student),
        "student_material": (course.material_path, student),
        "teacher_material": (teacher_material, teacher),
    }[view]
    response = await client.get(path, headers=user.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    material = body["materials"][0] if view == "student_module" else body
    assert material["has_homework"] is expected

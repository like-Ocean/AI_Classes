import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from AI import ai_service
from models import Question
from models import Test as DBTest
from tests.helpers import ai_test_payload


class FakeAI:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    async def generate_test(self, material_content, num_questions=5, question_types=None):
        self.calls.append(
            {
                "material_content": material_content,
                "num_questions": num_questions,
                "question_types": question_types,
            }
        )
        result = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def fake_ai(monkeypatch):
    def _install(*responses):
        fake = FakeAI(*responses)
        monkeypatch.setattr(ai_service, "generate_test", fake.generate_test)
        return fake

    return _install


async def _teacher_with_course(create_user, create_course_with_material, **kwargs):
    teacher = await create_user("teacher")
    course = await create_course_with_material(teacher, **kwargs)
    return teacher, course


async def test_successful_generation_creates_draft_test_with_questions(
    client, db_session, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(ai_test_payload(num_questions=4, title="Generated title"))
    teacher, course = await _teacher_with_course(create_user, create_course_with_material)

    response = await client.post(
        course.generate_test_path,
        json={"num_questions": 4, "question_types": ["single", "multiple"]},
        headers=teacher.headers,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "Generated title"
    assert body["status"] == "draft"
    assert body["generated_by_nn"] is True
    assert body["material_id"] == course.material_id
    assert len(body["questions"]) == 4
    assert all(len(q["options"]) == 3 for q in body["questions"])
    assert len(ai.calls) == 1
    assert ai.calls[0]["num_questions"] == 4
    assert ai.calls[0]["question_types"] == ["single", "multiple"]

    stored = await db_session.scalar(
        select(DBTest)
        .options(selectinload(DBTest.questions).selectinload(Question.options))
        .where(DBTest.id == body["id"])
    )
    assert stored.created_by == teacher.id
    assert len(stored.questions) == 4


async def test_generation_retries_once_after_failure(
    client, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(Exception("AI request timeout"), ai_test_payload(num_questions=3))
    teacher, course = await _teacher_with_course(create_user, create_course_with_material)

    response = await client.post(
        course.generate_test_path, json={"num_questions": 3}, headers=teacher.headers
    )

    assert response.status_code == 201, response.text
    assert len(ai.calls) == 2
    assert len(response.json()["questions"]) == 3


async def test_generation_returns_502_when_ai_keeps_failing(
    client, db_session, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(Exception("AI request timeout"))
    teacher, course = await _teacher_with_course(create_user, create_course_with_material)

    response = await client.post(
        course.generate_test_path, json={"num_questions": 3}, headers=teacher.headers
    )

    assert response.status_code == 502
    assert response.json()["detail"].startswith("AI generation failed:")
    assert "AI request timeout" in response.json()["detail"]
    assert len(ai.calls) == 2
    assert await db_session.scalar(select(func.count(DBTest.id))) == 0


async def test_second_generation_for_same_material_returns_409(
    client, db_session, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(ai_test_payload())
    teacher, course = await _teacher_with_course(create_user, create_course_with_material)
    payload = {"num_questions": 3}

    first = await client.post(course.generate_test_path, json=payload, headers=teacher.headers)
    second = await client.post(course.generate_test_path, json=payload, headers=teacher.headers)

    assert first.status_code == 201
    assert second.status_code == 409
    assert len(ai.calls) == 1
    assert await db_session.scalar(select(func.count(DBTest.id))) == 1


async def test_material_without_text_or_transcript_returns_400(
    client, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(ai_test_payload())
    teacher, course = await _teacher_with_course(
        create_user, create_course_with_material, text_content=None
    )

    response = await client.post(
        course.generate_test_path, json={"num_questions": 3}, headers=teacher.headers
    )

    assert response.status_code == 400
    assert ai.calls == []


async def test_video_transcript_is_used_as_source(
    client, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(ai_test_payload())
    teacher, course = await _teacher_with_course(
        create_user,
        create_course_with_material,
        material_type="video",
        text_content=None,
        transcript="Transcript of the lecture about decorators.",
    )

    response = await client.post(
        course.generate_test_path, json={"num_questions": 3}, headers=teacher.headers
    )

    assert response.status_code == 201, response.text
    assert ai.calls[0]["material_content"] == "Transcript of the lecture about decorators."


@pytest.mark.parametrize("question_types", [[], ["essay"], ["single", "text"]])
async def test_invalid_question_types_return_422_without_calling_ai(
    question_types, client, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(ai_test_payload())
    teacher, course = await _teacher_with_course(create_user, create_course_with_material)

    response = await client.post(
        course.generate_test_path,
        json={"num_questions": 3, "question_types": question_types},
        headers=teacher.headers,
    )

    assert response.status_code == 422
    assert ai.calls == []


async def test_unknown_material_and_target_return_404(
    client, fake_ai, create_user, create_course_with_material
):
    fake_ai(ai_test_payload())
    teacher, course = await _teacher_with_course(create_user, create_course_with_material)
    base = f"/api/ai/courses/{course.course_id}/modules/{course.module_id}/materials"

    unknown_source = await client.post(
        f"{base}/9999/generate-test", json={"num_questions": 3}, headers=teacher.headers
    )
    unknown_target = await client.post(
        course.generate_test_path,
        json={"num_questions": 3, "target_material_id": 9999},
        headers=teacher.headers,
    )

    assert unknown_source.status_code == 404
    assert unknown_target.status_code == 404


async def test_student_cannot_generate_tests(
    client, fake_ai, create_user, create_course_with_material
):
    ai = fake_ai(ai_test_payload())
    _, course = await _teacher_with_course(create_user, create_course_with_material)
    student = await create_user("student")

    response = await client.post(
        course.generate_test_path, json={"num_questions": 3}, headers=student.headers
    )

    assert response.status_code == 403
    assert ai.calls == []

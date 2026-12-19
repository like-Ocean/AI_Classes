import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from AI.ai_service import AIServiceError, ai_service
from AI.feedback import _create_fallback_feedback
from models import Test as Quiz, TestAttempt as Attempt


@pytest.fixture
async def quiz(client, create_user, create_course_with_material, enroll_student):
    teacher, student = await create_user('teacher'), await create_user('student')
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    root = f'/api/teacher/courses/{course.course_id}'
    module = f'{root}/modules/{course.module_id}'
    material = f'{module}/materials/{course.material_id}'
    tests = material.replace('/teacher/', '/test/') + '/tests'
    created = await client.post(tests, headers=teacher.headers, json={
        'title': 'Quiz', 'status': 'published', 'num_questions': 1, 'pass_threshold': 70})
    assert created.status_code == 201, created.text
    tid = created.json()['id']
    path = f'{tests}/{tid}'
    response = await client.post(path + '/questions', headers=teacher.headers, json={
        'type': 'single', 'position': 1, 'text': '2 + 2',
        'options': [{'content': '4', 'is_correct': True}, {'content': '5', 'is_correct': False}]})
    assert response.status_code == 201, response.text
    q = response.json()
    question = f'{path}/questions/{q["id"]}'
    oid = next(item['id'] for item in q['options'] if item['is_correct'])
    return SimpleNamespace(teacher=teacher, student=student, tid=tid, path=path, question=question,
                           student_path=f'{course.material_path}/tests/{tid}', qid=q['id'], oid=oid,
                           targets=[f'{question}/options/{oid}', question, path, material, module, root])


async def test_started_and_completed_attempts_block_deletion(client, quiz, session_factory, monkeypatch):
    async def unavailable(**kwargs):
        raise AIServiceError('Test provider unavailable')

    monkeypatch.setattr(ai_service, 'generate_feedback', unavailable)
    started = await client.post(quiz.student_path + '/start', headers=quiz.student.headers)
    assert started.status_code == 201
    aid = started.json()['id']
    for completed in (False, True):
        for path in quiz.targets:
            r = await client.delete(path, headers=quiz.teacher.headers)
            assert r.status_code == 409 and 'попытки' in r.json()['detail'], (path, r.text)
        if not completed:
            submitted = await client.post(f'{quiz.student_path}/attempts/{aid}/submit-with-feedback',
                headers=quiz.student.headers, json={'answers': [
                    {'question_id': quiz.qid, 'answer': {'selected_option_ids': [quiz.oid]}}]})
            assert submitted.status_code == 200, submitted.text
            assert 'Все ответы верны' in submitted.json()['feedback_text']
    result = await client.get(f'/api/students/test-attempts/{aid}/result', headers=quiz.student.headers)
    assert result.status_code == 200 and result.json()['score'] == 100
    async with session_factory() as db:
        assert await db.get(Attempt, aid) is not None
        assert await db.get(Quiz, quiz.tid) is not None


async def test_unused_question_and_test_can_be_deleted(client, quiz):
    for path in [quiz.question, quiz.path]:
        assert (await client.delete(path, headers=quiz.teacher.headers)).status_code == 200


async def test_pending_insert_serializes_with_delete(client, quiz, session_factory):
    async with session_factory() as db:
        await db.scalar(select(Quiz).where(Quiz.id == quiz.tid).with_for_update())
        attempt = Attempt(test_id=quiz.tid, user_id=quiz.student.id, attempt_number=1)
        db.add(attempt)
        await db.flush()
        deletion = asyncio.create_task(client.delete(quiz.path, headers=quiz.teacher.headers))
        await asyncio.sleep(0.1)
        assert not deletion.done()
        await db.commit()
        assert (await asyncio.wait_for(deletion, 5)).status_code == 409
        with pytest.raises(IntegrityError) as error:
            await db.execute(text('DELETE FROM tests WHERE id=:id'), {'id': quiz.tid})
        assert 'test_attempts_test_id_fkey' in str(error.value)
        await db.rollback()
        assert await db.scalar(select(Attempt.id).where(Attempt.test_id == quiz.tid)) is not None


@pytest.mark.parametrize('score, passed, correct, phrase', [
    (100, True, 4, 'Все ответы верны'), (75, True, 3, 'Повторите'), (25, False, 1, 'не пройден')])
def test_fallback_feedback(score, passed, correct, phrase):
    result = _create_fallback_feedback(dict(score=score, passed=passed, correct_count=correct,
                                            total_questions=4, material_title='Python'))
    assert phrase in result
    if correct == 4:
        assert 'ошиб' not in result.lower()


async def test_legacy_attempt_without_variant_can_finish_and_be_reviewed(client, quiz, session_factory):
    async with session_factory() as db:
        attempt = Attempt(test_id=quiz.tid, user_id=quiz.student.id, attempt_number=1)
        db.add(attempt)
        await db.flush()
        aid = attempt.id
        await db.commit()

    headers = quiz.student.headers
    preview = await client.get(quiz.student_path, headers=headers)
    assert preview.json()['attempt_id'] == aid
    assert preview.json()['deadline_at'] is None
    response = await client.post(f'{quiz.student_path}/attempts/{aid}/submit',
        headers=headers, json={'answers': [
            {'question_id': quiz.qid, 'answer': {'selected_option_ids': [quiz.oid]}}]})
    assert response.status_code == 200, response.text
    result = await client.get(f'/api/students/test-attempts/{aid}/result', headers=headers)
    assert result.json()['score'] == 100
    assert result.json()['questions_results'][0]['correct_option_ids'] is None

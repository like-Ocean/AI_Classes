import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from AI import ai_service
from core.time_utils import utcnow
from models import Question, Test as Quiz, TestAttempt as Attempt
from tests.helpers import ai_test_payload
from tests.test_course_versions import open_draft, save, publish


@pytest.fixture
async def bank(client, create_user, create_course_with_material, enroll_student):
    teacher = await create_user('teacher')
    student = await create_user('student')
    admin = await create_user('admin')
    course = await create_course_with_material(teacher)
    await enroll_student(student, teacher, course.course_id)
    cid = course.course_id
    draft = await open_draft(client, teacher, cid)
    root = f'/api/courses/{cid}'
    url = root + '/question-bank'
    mod = draft['content']['modules'][0]
    source = dict(module_position=mod['position'], material_position=mod['materials'][0]['position'],
                  expected_revision=draft['revision'])
    body = dict(category='Алгебра', type='single', difficulty='hard', text='Вопрос', hint_text='Подсказка',
                options=[dict(content='Да', is_correct=True), dict(content='Нет', is_correct=False)])
    ids = []
    for i in range(3):
        r = await client.post(url, json=dict(body, text=f'Вопрос {i}'), headers=teacher.headers)
        assert r.status_code == 201, r.text
        ids.append(r.json()['id'])
    return SimpleNamespace(cid=cid, course=course, root=root, url=url, ids=ids, body=body,
                           teacher=teacher, student=student, admin=admin, source=source)


async def build(client, bank, session_factory, **rules):
    b = bank
    payload = dict(b.source, question_ids=b.ids, title='Проверка', rules=rules, time_limit_seconds=120)
    r = await client.post(b.url + '/build-test', headers=b.teacher.headers, json=payload)
    assert r.status_code == 200, r.text
    assert (await client.post(b.url + '/build-test', headers=b.teacher.headers, json=payload)).status_code == 409
    draft = r.json()
    test = draft['content']['modules'][0]['materials'][0]['tests'][0]
    assert test['status'] == 'draft'
    test['status'] = 'published'
    r = await save(client, b.teacher, b.cid, draft)
    assert r.status_code == 200, r.text
    published = await publish(client, b.admin, b.cid, r.json()['revision'])
    assert published.status_code == 201, published.text
    async with session_factory() as db:
        b.tid = await db.scalar(select(Quiz.id).where(Quiz.material_id == b.course.material_id))
        b.qids = set(await db.scalars(select(Question.id).where(Question.test_id == b.tid)))
    b.path = f'{b.course.material_path}/tests/{b.tid}'
    b.stats = f'{b.root}/tests/{b.tid}/analytics'


def answer(q):
    correct = next(opt['id'] for opt in q['options'] if opt['content'] == 'Да')
    return dict(question_id=q['id'], answer=dict(selected_option_ids=[correct]))


async def test_bank_permissions_filter_and_generation(client, bank, create_user, monkeypatch):
    b = bank
    assert (await client.get(b.url, headers=b.student.headers)).status_code == 403
    other = await create_user('teacher')
    assert (await client.get(b.url, headers=other.headers)).status_code in (403, 404)
    assert (await client.get(b.url + '?difficulty=easy', headers=b.teacher.headers)).json() == []
    assert len((await client.get(b.url + '?category=Алгебра', headers=b.teacher.headers)).json()) == 3
    body = dict(b.source, category='ИИ', num_questions=3)

    async def invalid(**kwargs):
        return {'title': 'bad', 'questions': []}

    monkeypatch.setattr(ai_service, 'generate_test', invalid)
    assert (await client.post(b.url + '/generate', headers=b.teacher.headers, json=body)).status_code == 502
    assert len((await client.get(b.url, headers=b.teacher.headers)).json()) == 3

    async def generate(**kwargs):
        assert kwargs['material_content']
        return ai_test_payload()

    monkeypatch.setattr(ai_service, 'generate_test', generate)
    r = await client.post(b.url + '/generate', headers=b.teacher.headers, json=body)
    assert r.status_code == 201, r.text
    assert len(r.json()) == 3 and all(item['generated_by_nn'] for item in r.json())


async def test_random_variant_scoring_and_stats(client, bank, session_factory):
    b = bank
    await build(client, b, session_factory, sample_size=2, shuffle_options=True, shuffle_questions=True,
                max_attempts=1, hints='never', correct_answers='after_finish', mistakes='after_finish')
    h = b.student.headers
    assert (await client.get(b.path, headers=h)).json()['questions'] == []
    starts = await asyncio.gather(*(client.post(b.path + '/start', headers=h) for _ in range(2)))
    assert sorted(r.status_code for r in starts) == [201, 400], [r.text for r in starts]
    attempt = next(r.json() for r in starts if r.status_code == 201)
    assert attempt['deadline_at']
    questions = (await client.get(b.path, headers=h)).json()['questions']
    assert len(questions) == 2 and 'is_correct' not in str(questions)
    assert all(q['hint_text'] is None for q in questions)
    for key in b.ids:
        uri = f'{b.url}/{key}'
        assert (await client.put(uri, headers=b.teacher.headers, json=b.body)).status_code == 200
        assert (await client.delete(uri, headers=b.teacher.headers)).status_code == 204
    assert (await client.get(b.path, headers=h)).json()['questions'] == questions
    path = b.path + f"/attempts/{attempt['id']}"
    missing, = b.qids - {q['id'] for q in questions}
    assert (await client.post(path + '/answer', headers=h, json=dict(answer(questions[0]), question_id=missing))).status_code == 404
    assert (await client.get(path + f"/questions/{questions[0]['id']}/hint", headers=h)).status_code == 403
    for q in questions:
        r = await client.post(path + '/answer', headers=h, json=answer(q))
        assert r.status_code == 201, r.text
        assert r.json()['is_correct'] is None and 'partial_score' not in r.json()['answer']
    r = await client.post(path + '/finish', headers=h)
    assert r.json()['score'] == 100
    assert (await client.post(b.path + '/start', headers=h)).status_code == 403
    result = (await client.get(f"/api/students/test-attempts/{attempt['id']}/result", headers=h)).json()
    assert result['total_questions'] == 2
    assert all(q['is_correct'] and q['correct_option_ids'] for q in result['questions_results'])
    assert (await client.get(b.stats, headers=h)).status_code == 403
    stats = (await client.get(b.stats, headers=b.teacher.headers)).json()
    assert stats['average_score'] == stats['pass_percent'] == 100
    assert len(stats['hardest_questions']) == 2


async def test_expired_attempt_and_batch_review(client, bank, session_factory):
    b = bank
    await build(client, b, session_factory, sample_size=1, mistakes='never', hints='never',
                closes_at=(utcnow() + timedelta(days=1)).isoformat(), correct_answers='after_close')
    h = b.student.headers
    r = await client.post(b.path + '/start', headers=h)
    aid = r.json()['id']
    async with session_factory() as db:
        a = await db.get(Attempt, aid)
        a.deadline_at = utcnow() - timedelta(seconds=1)
        await db.commit()
    r = await client.post(f'{b.path}/attempts/{aid}/submit', headers=h, json={'answers': []})
    assert r.status_code == 409
    retry = await client.post(b.path + '/start', headers=h)
    assert retry.json()['attempt_number'] == 2
    aid = retry.json()['id']
    q, = (await client.get(b.path, headers=h)).json()['questions']
    r = await client.post(f'{b.path}/attempts/{aid}/submit-with-feedback',
                          headers=h, json={'answers': [answer(q)]})
    assert r.json()['score'] == 100 and r.json()['feedback_text'] is None
    result = (await client.get(f'/api/students/test-attempts/{aid}/result', headers=h)).json()
    item, = result['questions_results']
    assert item['correct_option_ids'] is item['is_correct'] is item['partial_score'] is None
    assert 'partial_score' not in item['student_answer']
    stats = (await client.get(b.stats, headers=b.teacher.headers)).json()
    assert stats['completed'] == 2 and stats['average_score'] == stats['pass_percent'] == 50


async def test_in_progress_variant_survives_publication(client, bank, session_factory):
    b = bank
    await build(client, b, session_factory, sample_size=1)
    h = b.student.headers
    start = await client.post(b.path + '/start', headers=h)
    aid = start.json()['id']
    before = (await client.get(b.path, headers=h)).json()
    draft = await open_draft(client, b.teacher, b.cid)
    test = draft['content']['modules'][0]['materials'][0]['tests'][0]
    test['title'] = 'Исправленный тест'
    test['rules']['sample_size'] = 3
    revision = (await save(client, b.teacher, b.cid, draft)).json()['revision']
    assert (await publish(client, b.admin, b.cid, revision)).status_code == 201
    resumed = await client.get(b.path, headers=h)
    assert resumed.json() == before
    r = await client.post(f'{b.path}/attempts/{aid}/submit', headers=h,
                          json=dict(answers=[answer(before['questions'][0])]))
    assert r.status_code == 200 and r.json()['score'] == 100, r.text
    result = await client.get(f'/api/students/test-attempts/{aid}/result', headers=h)
    assert result.json()['test_title'] == 'Проверка'
    assert (await client.post(b.path + '/start', headers=h)).status_code == 404
    assert (await client.get(b.stats, headers=b.teacher.headers)).json()['completed'] == 1


async def test_scheduled_review_and_unavailable_windows(client, bank, session_factory, monkeypatch):
    b = bank
    now = utcnow()
    opens, closes = now + timedelta(minutes=1), now + timedelta(minutes=2)
    await build(client, b, session_factory, sample_size=1, opens_at=opens.isoformat(),
                closes_at=closes.isoformat(), hints='after_close', mistakes='after_close',
                correct_answers='after_close')
    h = b.student.headers
    assert (await client.post(b.path + '/start', headers=h)).status_code == 403
    assert (await client.get(b.path, headers=h)).status_code == 403
    for module in ('service.student_test_service', 'helpers.tests.variant_helper'):
        monkeypatch.setattr(module + '.utcnow', lambda: opens)
    start = await client.post(b.path + '/start', headers=h)
    aid = start.json()['id']
    q, = (await client.get(b.path, headers=h)).json()['questions']
    wrong = next(o['id'] for o in q['options'] if o['content'] == 'Нет')
    r = await client.post(f'{b.path}/attempts/{aid}/submit', headers=h, json={
        'answers': [{'question_id': q['id'], 'answer': {'selected_option_ids': [wrong]}}]})
    assert r.json()['score'] == 0
    path = f'/api/students/test-attempts/{aid}/result'
    item, = (await client.get(path, headers=h)).json()['questions_results']
    assert item['is_correct'] is item['correct_option_ids'] is item['hint_text'] is None
    for module in ('service.student_test_service', 'helpers.tests.variant_helper'):
        monkeypatch.setattr(module + '.utcnow', lambda: closes)
    assert (await client.post(b.path + '/start', headers=h)).status_code == 403
    item, = (await client.get(path, headers=h)).json()['questions_results']
    assert item['is_correct'] is False and item['hint_text'] == 'Подсказка'
    assert item['correct_option_ids'] == answer(q)['answer']['selected_option_ids']


async def test_invalid_pool_and_mixed_courses_are_rejected(client, bank, create_course_with_material):
    b = bank
    other = await create_course_with_material(b.teacher, title='Other course')
    other_url = f'/api/courses/{other.course_id}/question-bank'
    fid = (await client.post(other_url, headers=b.teacher.headers, json=b.body)).json()['id']
    for ids, rules, status in [([fid], {}, 404), ([b.ids[0]] * 2, {}, 422),
                               (b.ids, {'sample_size': 4}, 422), (b.ids, {'hints': 'after_close'}, 422)]:
        payload = dict(b.source, question_ids=ids, title='Тест', rules=rules)
        response = await client.post(b.url + '/build-test', headers=b.teacher.headers, json=payload)
        assert response.status_code == status, response.text


async def test_other_organization_cannot_read_bank(client, bank):
    result = await client.post('/api/admin/tenants', headers=bank.admin.headers,
                               json=dict(hostname='other.school.example', name='Школа'))
    assert result.status_code == 201
    headers = {**bank.admin.headers, 'Host': 'other.school.example'}
    assert (await client.get(bank.url, headers=headers)).status_code == 404
    assert (await client.delete(f'{bank.url}/{bank.ids[0]}', headers=headers)).status_code == 404
    assert len((await client.get(bank.url, headers=bank.teacher.headers)).json()) == 3


async def test_bank_rejects_generation_for_stale_revision(client, bank, monkeypatch):
    async def generate(**kwargs):
        draft = await open_draft(client, bank.teacher, bank.cid)
        draft['content']['title'] = 'Изменение во время генерации'
        assert (await save(client, bank.teacher, bank.cid, draft)).status_code == 200
        return ai_test_payload()

    monkeypatch.setattr(ai_service, 'generate_test', generate)
    result = await asyncio.wait_for(client.post(bank.url + '/generate', headers=bank.teacher.headers,
                                                json=dict(bank.source, category='ИИ', num_questions=3)), 10)
    assert result.status_code == 409, result.text
    assert len((await client.get(bank.url, headers=bank.teacher.headers)).json()) == 3


async def test_question_bank_openapi(client):
    response = await client.get('/openapi.json')
    assert response.status_code == 200
    paths = response.json()['paths']
    root = '/api/courses/{course_id}'
    assert 'post' in paths[root + '/question-bank/build-test']
    assert 'post' in paths[root + '/question-bank/generate']
    assert 'get' in paths[root + '/tests/{test_id}/analytics']

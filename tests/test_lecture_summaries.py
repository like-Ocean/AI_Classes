import asyncio
import hashlib
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import func, select, update
from contracts.summary_schemas import SummarySection
from core.config import settings
from contracts.media_jobs import SummaryPayload
from helpers.summaries.summary_helper import split_transcription, summary_path
from helpers.transcriptions.transcription_helper import TranscriptionDocument, transcript_path
from models import Job, LectureSummaryArtifact, Material, TranscriptionArtifact
from tests.test_transcriptions import audio as audio, fake_recognizer as fake_recognizer, material_transcript
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.helpers.summaries.storage_helper import cache_name
    from worker.AI.ai_service import AIService, AIServiceError
    from worker.handlers.lecture_summary import summarize_lecture
    from worker.queue import PostgresQueue
    from worker.runtime import Worker


@pytest.fixture(autouse=True)
def summary_config(monkeypatch):
    for name, value in {'AI_PROVIDER': 'openrouter', 'OPENROUTER_API_KEY': 'fake-summary-key',
                        'OPENROUTER_MODEL': 'test/summary-model', 'SUMMARY_CHUNK_CHARS': 100}.items():
        monkeypatch.setattr(settings, name, value)


@pytest.fixture
async def ready_audio(audio, fake_recognizer, session_factory):
    queue = PostgresQueue(session_factory, 'transcription-for-summary')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    return audio


def note(data, combine=False):
    text = 'Combined lecture' if combine else data['text'][:40]
    return SummarySection(title=text, summary='A factual summary of the supplied lecture.',
                          key_points=['First important point', 'Second important point'])


@pytest.fixture
def fake_summary_ai(monkeypatch):
    calls = []

    async def summarize(self, data, **kwargs):
        calls.append((data, kwargs))
        return note(data, kwargs.get('combine', False))

    monkeypatch.setattr(AIService, 'summarize_lecture', summarize)
    return calls


async def rewrite_transcription(factory, count=4, empty=False):
    document = TranscriptionDocument(language='ru', duration_seconds=count * 2,
        segments=[] if empty else [{'start': index * 2, 'end': index * 2 + 2,
                                   'text': f'Part {index}: ' + 'lecture facts ' * 4} for index in range(count)])
    async with factory() as db:
        artifact = await db.scalar(select(TranscriptionArtifact))
        data = document.model_dump_json().encode()
        transcript_path(settings.PROCESSED_DIR, artifact.relative_path).write_bytes(data)
        artifact.sha256 = hashlib.sha256(data).hexdigest()
        artifact.size_bytes = len(data)
        artifact.duration_seconds = document.duration_seconds
        artifact.segment_count = len(document.segments)
        await db.commit()
    return document


async def enqueue(client, teacher, file_id):
    response = await client.post(f'/api/files/{file_id}/summary', headers=teacher.headers)
    assert response.status_code == 202, response.text
    return UUID(response.json()['task_id'])


async def make_due(factory, task_id):
    async with factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(available_at=func.clock_timestamp()))
        await db.commit()


@requires_worker
async def test_explicit_summary_permissions_cache_and_manual_text_are_preserved(
    ready_audio, fake_summary_ai, client, session_factory, create_user, enroll_student
):
    teacher, course, file_id, _ = ready_audio
    student, stranger = await create_user('student'), await create_user('teacher')
    await enroll_student(student, teacher, course.course_id)
    url = f'/api/files/{file_id}/summary'
    assert (await client.get(url, headers=teacher.headers)).json()['status'] == 'not_requested'
    assert fake_summary_ai == []
    assert (await client.post(url, headers=student.headers)).status_code == 403
    assert (await client.post(url, headers=stranger.headers)).status_code == 403
    assert (await client.get(url)).status_code == 401
    for suffix in ('', '/result'):
        assert (await client.get(url + suffix, headers=stranger.headers)).status_code == 403
    before = await material_transcript(session_factory, course)
    tasks = await asyncio.gather(*[enqueue(client, teacher, file_id) for _ in range(4)])
    assert len(set(tasks)) == 1
    assert fake_summary_ai == []
    queue = PostgresQueue(session_factory, 'summary-test')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    status = (await client.get(url, headers=student.headers)).json()
    assert status['status'] == 'done', status
    assert status['result']['request_count'] == 1
    assert status['result']['result_url'] == url + '/result'
    result = await client.get(url + '/result', headers=student.headers)
    assert result.status_code == 200, result.text
    assert result.json()['chapters'][0]['start'] == 0
    assert result.json()['chapters'][0]['end'] == 3
    assert result.headers['cache-control'] == 'private, no-store'
    assert await material_transcript(session_factory, course) == before
    assert (await client.post(url, headers=teacher.headers)).json()['status'] == 'done'
    assert len(fake_summary_ai) == 1 and await queue.claim(('lecture.summary',)) is None
    async with session_factory() as db:
        job = await db.get(Job, tasks[0])
        assert 'text' not in job.payload and 'summary' not in job.result and 'chapters' not in job.result
        assert await db.scalar(select(func.count()).select_from(LectureSummaryArtifact)) == 1
    assert (await client.delete(f'/api/teacher/courses/{course.course_id}/students/{student.id}', headers=teacher.headers)).status_code == 200
    assert (await client.get(url + '/result', headers=student.headers)).status_code == 403


@requires_worker
async def test_map_reduce_has_server_generated_chapter_timestamps(ready_audio, fake_summary_ai, client, session_factory):
    teacher, _, file_id, _ = ready_audio
    document = await rewrite_transcription(session_factory)
    await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'map-reduce')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    result = await client.get(f'/api/files/{file_id}/summary/result', headers=teacher.headers)
    assert result.status_code == 200, result.text
    assert len(fake_summary_ai) == 5
    assert [item['start'] for item in result.json()['chapters']] == [0, 2, 4, 6]
    assert [item['end'] for item in result.json()['chapters']] == [2, 4, 6, 8]
    assert result.json()['duration_seconds'] == document.duration_seconds
    assert fake_summary_ai[-1][1]['combine'] is True


@requires_worker
async def test_retry_resumes_completed_parts_and_counts_failed_requests(
    ready_audio, client, session_factory, monkeypatch
):
    teacher, _, file_id, _ = ready_audio
    await rewrite_transcription(session_factory)
    calls = []

    async def unstable(self, data, **kwargs):
        calls.append((data, kwargs))
        if len(calls) == 2:
            raise AIServiceError('Private provider response')
        return note(data, kwargs.get('combine', False))

    monkeypatch.setattr(AIService, 'summarize_lecture', unstable)
    task_id = await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'resume-summary')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    status = (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()
    assert status['status'] == 'pending' and status['error_code'] == 'summary_ai_error'
    assert 'Private' not in str(status)
    await make_due(session_factory, task_id)
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    status = (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()
    assert status['status'] == 'done', status
    assert len(calls) == 6 and status['result']['request_count'] == 6
    assert sum(isinstance(data, dict) and data.get('start') == 0 for data, _ in calls) == 1


@requires_worker
async def test_budget_survives_manual_retry(ready_audio, client, session_factory, fake_summary_ai, monkeypatch):
    teacher, _, file_id, _ = ready_audio
    await rewrite_transcription(session_factory, count=2)
    monkeypatch.setattr(settings, 'SUMMARY_MAX_REQUESTS', 1)
    task_id = await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'budget-summary')
    for attempt in range(2):
        if attempt:
            assert (await client.post(f'/api/jobs/{task_id}/retry', headers=teacher.headers)).status_code == 202
        await Worker(queue).execute(await queue.claim(('lecture.summary',)))
        status = (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()
        assert status['status'] == 'failed' and status['error_code'] == 'summary_request_limit'
    assert len(fake_summary_ai) == 1


@requires_worker
async def test_stale_attempt_cannot_publish_but_new_attempt_reuses_final_cache(
    ready_audio, client, session_factory, fake_summary_ai
):
    teacher, _, file_id, _ = ready_audio
    task_id = await enqueue(client, teacher, file_id)
    old = PostgresQueue(session_factory, 'stale-summary')
    claimed = await old.claim(('lecture.summary',))
    draft = await summarize_lecture(claimed.payload, session_factory, settings)
    async with session_factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(lease_expires_at=func.clock_timestamp()))
        await db.commit()
    assert not await old.finish(claimed, draft)
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(LectureSummaryArtifact)) == 0
    new = PostgresQueue(session_factory, 'new-summary')
    assert await new.claim(('lecture.summary',)) is None
    await make_due(session_factory, task_id)
    await Worker(new).execute(await new.claim(('lecture.summary',)))
    assert len(fake_summary_ai) == 1
    assert (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()['status'] == 'done'


@pytest.mark.parametrize('damage', ['missing', 'corrupt'])
@requires_worker
async def test_final_cache_can_be_rebuilt_from_checkpoints_without_new_ai_calls(
    damage, ready_audio, client, session_factory, fake_summary_ai
):
    teacher, _, file_id, _ = ready_audio
    await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'rebuild-summary')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    async with session_factory() as db:
        artifact = await db.scalar(select(LectureSummaryArtifact))
    path = summary_path(settings.PROCESSED_DIR, artifact.relative_path)
    if damage == 'missing':
        path.unlink()
    else:
        original = path.read_bytes()
        path.write_bytes(original.replace(b'factual', b'fiction'))
        assert path.stat().st_size == len(original)
    response = await client.get(f'/api/files/{file_id}/summary/result', headers=teacher.headers)
    assert response.status_code == (404 if damage == 'missing' else 409)
    reply = await client.post(f'/api/files/{file_id}/summary', headers=teacher.headers)
    assert reply.json()['status'] == 'pending'
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    assert (await client.get(f'/api/files/{file_id}/summary/result', headers=teacher.headers)).status_code == 200
    assert len(fake_summary_ai) == 1


@requires_worker
async def test_changed_transcription_fences_summary_publication(ready_audio, client, session_factory, fake_summary_ai):
    teacher, _, file_id, _ = ready_audio
    await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'changed-source-summary')
    claim = await queue.claim(('lecture.summary',))
    draft = await summarize_lecture(claim.payload, session_factory, settings)
    async with session_factory() as db:
        await db.execute(update(TranscriptionArtifact).values(sha256='f' * 64))
        await db.commit()
    assert not await queue.finish(claim, draft)
    assert (await client.get(f'/api/files/{file_id}/summary/result', headers=teacher.headers)).status_code == 404


async def test_pending_transcription_does_not_enqueue_summary(audio, client, session_factory):
    teacher, _, file_id, _ = audio
    reply = await client.post(f'/api/files/{file_id}/summary', headers=teacher.headers)
    assert reply.status_code == 409
    async with session_factory() as db:
        assert await db.scalar(select(Job.id).where(Job.file_id == file_id, Job.type == 'lecture.summary')) is None


@pytest.mark.parametrize('case', ['empty', 'source_limit', 'chunk_limit', 'credentials'])
@requires_worker
async def test_invalid_summary_requests_do_not_enqueue_or_call_ai(
    case, ready_audio, client, session_factory, monkeypatch, fake_summary_ai
):
    teacher, _, file_id, _ = ready_audio
    if case == 'empty':
        await rewrite_transcription(session_factory, empty=True)
    elif case == 'source_limit':
        monkeypatch.setattr(settings, 'SUMMARY_MAX_SOURCE_CHARS', 1)
    elif case == 'chunk_limit':
        await rewrite_transcription(session_factory)
        monkeypatch.setattr(settings, 'SUMMARY_MAX_CHUNKS', 1)
    else:
        monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', '')
    reply = await client.post(f'/api/files/{file_id}/summary', headers=teacher.headers)
    assert reply.status_code == {'empty': 409, 'source_limit': 413, 'chunk_limit': 413, 'credentials': 503}[case]
    assert fake_summary_ai == []
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job).where(Job.type == 'lecture.summary')) == 0


@requires_worker
async def test_damaged_checkpoint_does_not_reset_budget(ready_audio, client, session_factory, fake_summary_ai):
    teacher, _, file_id, _ = ready_audio
    await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'checkpoint-summary')
    claim = await queue.claim(('lecture.summary',))
    payload = SummaryPayload.model_validate(claim.payload)
    path = Path(settings.PROCESSED_DIR) / 'summary-progress' / f'{cache_name(payload)}.json'
    path.parent.mkdir(parents=True)
    path.write_text('invalid private checkpoint')
    await Worker(queue).execute(claim)
    status = (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()
    assert status['status'] == 'failed' and status['error_code'] == 'summary_checkpoint_invalid'
    assert fake_summary_ai == []


async def test_chunking_preserves_words_and_handles_oversized_segments():
    document = TranscriptionDocument(language='ru', duration_seconds=10,
        segments=[{'start': 0, 'end': 10, 'text': 'verylongword' * 50 + ' final words'}])
    chunks = split_transcription(document, settings)
    assert all(len(chunk.text) <= settings.SUMMARY_CHUNK_CHARS for chunk in chunks)
    assert ''.join(chunk.text.replace(' ', '') for chunk in chunks) == document.text.replace(' ', '')
    assert all(chunk.start == 0 and chunk.end == 10 for chunk in chunks)


@requires_worker
async def test_hierarchical_reduce_bounds_every_request(ready_audio, client, session_factory, monkeypatch):
    teacher, _, file_id, _ = ready_audio
    await rewrite_transcription(session_factory, count=12)
    monkeypatch.setattr(settings, 'SUMMARY_REDUCE_CHARS', 8000)
    calls = []

    async def large_notes(self, data, **kwargs):
        calls.append((data, kwargs))
        return SummarySection(title=f'Lecture section {len(calls)}', summary='S' * 1200,
            key_points=[str(index) + 'x' * 199 for index in range(6)])

    monkeypatch.setattr(AIService, 'summarize_lecture', large_notes)
    await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'hierarchical-summary')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    response = await client.get(f'/api/files/{file_id}/summary/result', headers=teacher.headers)
    assert response.status_code == 200, response.text
    import json
    reductions = [data for data, kwargs in calls if kwargs.get('combine')]
    assert len(reductions) > 1
    assert all(len(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))) <= 8000 for data in reductions)
    assert len(response.json()['chapters']) == 12


@requires_worker
async def test_cancelled_generation_preserves_completed_parts_and_reservation(
    ready_audio, client, session_factory, monkeypatch
):
    teacher, _, file_id, _ = ready_audio
    await rewrite_transcription(session_factory, count=2)
    entered = asyncio.Event()
    calls = []

    async def blocked(self, data, **kwargs):
        calls.append((data, kwargs))
        if len(calls) == 2:
            entered.set()
            await asyncio.Event().wait()
        return note(data, kwargs.get('combine', False))

    monkeypatch.setattr(AIService, 'summarize_lecture', blocked)
    task_id = await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'cancel-summary')
    running = asyncio.create_task(Worker(queue).execute(await queue.claim(('lecture.summary',))))
    await asyncio.wait_for(entered.wait(), 5)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    status = (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()
    assert status['status'] == 'pending' and status['error_code'] == 'worker_shutdown'
    await make_due(session_factory, task_id)
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    status = (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()
    assert status['status'] == 'done' and status['result']['request_count'] == 4
    assert sum(isinstance(data, dict) and data.get('start') == 0 for data, _ in calls) == 1


@requires_worker
async def test_overall_summary_timeout_is_retryable(ready_audio, client, session_factory, monkeypatch):
    teacher, _, file_id, _ = ready_audio

    async def blocked(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(AIService, 'summarize_lecture', blocked)
    await enqueue(client, teacher, file_id)
    config = settings.model_copy(update={'SUMMARY_TIMEOUT_SECONDS': 1})
    queue = PostgresQueue(session_factory, 'summary-timeout', config)
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    status = (await client.get(f'/api/files/{file_id}/summary', headers=teacher.headers)).json()
    assert status['status'] == 'pending' and status['error_code'] == 'timeout'


@requires_worker
async def test_source_removed_before_work_does_not_call_ai(ready_audio, client, session_factory, fake_summary_ai):
    from sqlalchemy import delete
    teacher, _, file_id, _ = ready_audio
    task_id = await enqueue(client, teacher, file_id)
    async with session_factory() as db:
        await db.execute(delete(TranscriptionArtifact))
        await db.commit()
    queue = PostgresQueue(session_factory, 'source-gone-summary')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    async with session_factory() as db:
        job = await db.get(Job, task_id)
        assert job.status == 'failed' and job.error_code == 'summary_source_changed'
    assert fake_summary_ai == []


@requires_worker
async def test_cached_summary_remains_readable_when_key_is_removed(
    ready_audio, client, session_factory, fake_summary_ai, monkeypatch
):
    teacher, _, file_id, _ = ready_audio
    await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'cached-no-key-summary')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', '')
    url = f'/api/files/{file_id}/summary'
    assert (await client.get(url + '/result', headers=teacher.headers)).status_code == 200
    assert (await client.post(url, headers=teacher.headers)).json()['status'] == 'done'
    assert len(fake_summary_ai) == 1


@requires_worker
async def test_plan_downgrade_keeps_existing_summary(ready_audio, fake_summary_ai, client, session_factory, create_user):
    teacher, _, file_id, _ = ready_audio
    await enqueue(client, teacher, file_id)
    queue = PostgresQueue(session_factory, 'plan-downgrade')
    await Worker(queue).execute(await queue.claim(('lecture.summary',)))
    admin = await create_user('admin')
    url = f'/api/files/{file_id}/summary'
    original = await client.get(url + '/result', headers=teacher.headers)
    assert original.status_code == 200
    assert (await client.put('/api/admin/tenants/1/plan', headers=admin.headers, json={'plan':'Default'})).status_code == 200
    assert (await client.post(url, headers=teacher.headers)).status_code == 403
    assert (await client.get(url + '/result', headers=teacher.headers)).json() == original.json()

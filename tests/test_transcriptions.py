import asyncio
import io
import json
from pathlib import Path
from uuid import UUID
import wave

import pytest
from sqlalchemy import func, select, update
from core.config import settings
from helpers.jobs.job_helper import TaskError
from helpers.transcriptions.transcription_helper import TranscriptionDocument, transcript_path
from models import Job, Material, MaterialTranscription, TranscriptionArtifact
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.handlers.transcribe_audio import transcribe_audio
    from worker.queue import PostgresQueue
    from worker.runtime import Worker


def wav_bytes():
    output = io.BytesIO()
    with wave.open(output, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(b'\0\0' * 16000)
    return output.getvalue()


def attachment_path(course):
    return f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}/materials/{course.material_id}/files'


@pytest.fixture
async def audio(client, create_user, create_course_with_material):
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher, material_type='video', text_content=None)
    uploaded = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                                files={'file': ('lecture.wav', wav_bytes(), 'audio/wav')})
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()['id']
    url = f'/api/files/{file_id}/transcription'
    assert uploaded.json()['transcription_status_url'] == url
    attached = await client.post(attachment_path(course), json=[file_id], headers=teacher.headers)
    assert attached.status_code == 200, attached.text
    status = (await client.get(url, headers=teacher.headers)).json()
    assert status['status'] == 'pending', status
    return teacher, course, file_id, UUID(status['task_id'])


@pytest.fixture
def fake_recognizer(monkeypatch):
    calls = []

    async def recognize(work, config):
        calls.append(work)
        output = work / 'result.json'
        output.write_text(json.dumps({'schema_version': 1, 'language': 'ru', 'duration_seconds': 3,
            'segments': [{'start': 0, 'end': 1, 'text': 'Python variables.'},
                         {'start': 1, 'end': 3, 'text': 'Functions return values.'}]}))
        return output

    monkeypatch.setattr('worker.handlers.transcribe_audio.recognize', recognize)
    return calls


async def material_transcript(factory, course):
    async with factory() as db:
        return await db.scalar(select(Material.transcript).where(Material.id == course.material_id))


@requires_worker
async def test_segments_permissions_and_idempotent_application(
    audio, client, session_factory, fake_recognizer, create_user, enroll_student
):
    teacher, course, file_id, task_id = audio
    student, stranger = await create_user('student'), await create_user('teacher')
    await enroll_student(student, teacher, course.course_id)
    url = f'/api/files/{file_id}/transcription'
    assert (await client.post(url, headers=student.headers)).status_code == 403
    assert (await client.post(url, headers=stranger.headers)).status_code == 403
    assert (await client.get(url)).status_code == 401
    for suffix in ('', '/result'):
        assert (await client.get(url + suffix, headers=stranger.headers)).status_code == 403
    replies = await asyncio.gather(*[client.post(url, headers=teacher.headers) for _ in range(4)])
    assert all(reply.json()['task_id'] == str(task_id) for reply in replies)
    queue = PostgresQueue(session_factory, 'audio-test')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    status = (await client.get(url, headers=student.headers)).json()
    assert status['status'] == 'done', status
    assert status['result']['segment_count'] == 2
    result = await client.get(url + '/result', headers=student.headers)
    assert result.status_code == 200, result.text
    assert result.json()['text'] == 'Python variables. Functions return values.'
    assert result.json()['segments'][1]['start'] == 1
    assert result.headers['cache-control'] == 'private, no-store'
    assert await material_transcript(session_factory, course) == result.json()['text']
    assert (await client.post(url, headers=teacher.headers)).json()['status'] == 'done'
    assert await queue.claim(('audio.transcribe',)) is None
    assert len(fake_recognizer) == 1
    async with session_factory() as db:
        job = await db.get(Job, task_id)
        assert 'segments' not in job.result and 'text' not in job.result
        assert await db.scalar(select(func.count()).select_from(MaterialTranscription)) == 1


@requires_worker
async def test_cached_audio_applies_to_another_material_and_reattach_does_not_duplicate(
    audio, client, session_factory, fake_recognizer, create_course_with_material
):
    teacher, course, file_id, _ = audio
    queue = PostgresQueue(session_factory, 'cached-audio')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    text = await material_transcript(session_factory, course)
    second = await create_course_with_material(teacher, material_type='video', text_content=None, transcript='Manual introduction')
    reply = await client.post(attachment_path(second), json=[file_id], headers=teacher.headers)
    assert reply.status_code == 200, reply.text
    assert (await material_transcript(session_factory, second)).startswith('Manual introduction')
    assert (await material_transcript(session_factory, second)).endswith(text)
    assert (await client.delete(attachment_path(course) + f'/{file_id}', headers=teacher.headers)).status_code == 200
    assert (await client.post(attachment_path(course), json=[file_id], headers=teacher.headers)).status_code == 200
    assert await material_transcript(session_factory, course) == text
    assert len(fake_recognizer) == 1


@requires_worker
async def test_detached_audio_is_not_appended_to_material(
    audio, client, session_factory, fake_recognizer, create_user, enroll_student
):
    teacher, course, file_id, _ = audio
    student = await create_user('student')
    await enroll_student(student, teacher, course.course_id)
    queue = PostgresQueue(session_factory, 'detached-audio')
    claim = await queue.claim(('audio.transcribe',))
    draft = await transcribe_audio(claim.payload, session_factory, settings)
    assert (await client.delete(attachment_path(course) + f'/{file_id}', headers=teacher.headers)).status_code == 200
    assert await queue.finish(claim, draft)
    assert await material_transcript(session_factory, course) is None
    assert (await client.get(f'/api/files/{file_id}/transcription/result', headers=student.headers)).status_code == 403


@requires_worker
async def test_restart_reuses_disk_cache_and_rejects_stale_application(audio, session_factory, fake_recognizer):
    _, course, _, task_id = audio
    old = PostgresQueue(session_factory, 'old-audio')
    claim = await old.claim(('audio.transcribe',))
    draft = await transcribe_audio(claim.payload, session_factory, settings)
    async with session_factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(lease_expires_at=func.clock_timestamp()))
        await db.commit()
    assert not await old.finish(claim, draft)
    assert await material_transcript(session_factory, course) is None
    new = PostgresQueue(session_factory, 'new-audio')
    assert await new.claim(('audio.transcribe',)) is None
    async with session_factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(available_at=func.clock_timestamp()))
        await db.commit()
    await Worker(new).execute(await new.claim(('audio.transcribe',)))
    assert len(fake_recognizer) == 1
    assert await material_transcript(session_factory, course) == draft.document.text


@requires_worker
async def test_manual_edit_survives_first_publication_and_cache_rebuild(
    audio, client, session_factory, fake_recognizer
):
    teacher, course, file_id, _ = audio
    queue = PostgresQueue(session_factory, 'manual-audio')
    claim = await queue.claim(('audio.transcribe',))
    draft = await transcribe_audio(claim.payload, session_factory, settings)
    material_url = attachment_path(course).removesuffix('/files')
    edited = await client.put(material_url, headers=teacher.headers, json={'transcript': 'Manual text'})
    assert edited.status_code == 200, edited.text
    assert await queue.finish(claim, draft)
    assert (await material_transcript(session_factory, course)).startswith('Manual text')
    edited = await client.put(material_url, headers=teacher.headers, json={'transcript': 'Corrected by teacher'})
    assert edited.status_code == 200
    transcript_path(settings.PROCESSED_DIR, draft.relative_path).unlink()
    url = f'/api/files/{file_id}/transcription'
    assert (await client.get(url, headers=teacher.headers)).json()['error_code'] == 'cache_missing'
    assert (await client.post(url, headers=teacher.headers)).json()['status'] == 'pending'
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    assert await material_transcript(session_factory, course) == 'Corrected by teacher'
    assert len(fake_recognizer) == 2


@pytest.mark.parametrize('code', ['invalid_media', 'transcription_limit', 'model_unavailable'])
@requires_worker
async def test_recognition_failure_keeps_source_and_supports_retry(
    code, audio, client, session_factory, monkeypatch
):
    teacher, course, file_id, task_id = audio

    async def fail(*args):
        raise TaskError(code, permanent=True)

    monkeypatch.setattr('worker.handlers.transcribe_audio.recognize', fail)
    queue = PostgresQueue(session_factory, 'failed-audio')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    status = (await client.get(f'/api/files/{file_id}/transcription', headers=teacher.headers)).json()
    assert status['status'] == 'failed' and status['error_code'] == code
    assert await material_transcript(session_factory, course) is None
    assert (await client.get(f'/api/files/{file_id}/download', headers=teacher.headers)).status_code == 200
    assert (await client.post(f'/api/jobs/{task_id}/retry', headers=teacher.headers)).status_code == 202
    assert not list(Path(settings.TRANSCRIPTION_WORK_DIR).glob('transcription-*'))


@requires_worker
async def test_cancelled_recognition_cleans_work_and_keeps_job_retryable(
    audio, session_factory, monkeypatch
):
    _, course, _, task_id = audio
    started = asyncio.Event()

    async def block(work, config):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr('worker.handlers.transcribe_audio.recognize', block)
    queue = PostgresQueue(session_factory, 'cancel-audio')
    task = asyncio.create_task(Worker(queue).execute(await queue.claim(('audio.transcribe',))))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with session_factory() as db:
        job = await db.get(Job, task_id)
        assert job.status == 'pending' and job.error_code == 'worker_shutdown'
    assert await material_transcript(session_factory, course) is None
    assert not list(Path(settings.TRANSCRIPTION_WORK_DIR).glob('transcription-*'))


@pytest.mark.parametrize('segments', [
    [{'start': 2, 'end': 1, 'text': 'bad'}],
    [{'start': 0, 'end': 10, 'text': 'outside'}],
    [{'start': float('nan'), 'end': 1, 'text': 'bad'}],
    [{'start': 0, 'end': 1, 'text': 'bad\x00text'}],
])
async def test_invalid_segments_are_rejected(segments):
    with pytest.raises(ValueError):
        TranscriptionDocument(language='ru', duration_seconds=3, segments=segments)


@requires_worker
async def test_real_subprocess_timeout_kills_the_process_group(tmp_path, monkeypatch):
    import os
    import sys
    from worker.helpers.transcriptions.process_helper import recognize
    work = tmp_path / 'work'
    work.mkdir()
    binary = tmp_path / 'fake-whisper'
    binary.write_text('#!/bin/sh\necho $$ > launcher.pid\nsleep 30 &\necho $! > child.pid\nwait\n')
    binary.chmod(0o755)
    monkeypatch.setattr(sys, 'executable', str(binary))
    config = settings.model_copy(update={'TRANSCRIPTION_TIMEOUT_SECONDS': 3, 'TRANSCRIPTION_SANDBOX_UID': None})
    with pytest.raises(TimeoutError):
        await recognize(work, config)
    for name in ('launcher.pid', 'child.pid'):
        pid = int((work / name).read_text())
        for _ in range(30):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail('Timed out recognizer left a running child')


@requires_worker
async def test_ready_transcript_can_be_used_for_ai_generation(
    audio, client, session_factory, fake_recognizer, monkeypatch
):
    from AI import ai_service
    from tests.helpers import ai_test_payload
    teacher, course, _, _ = audio
    calls = []

    async def generate(**kwargs):
        calls.append(kwargs)
        return ai_test_payload()

    monkeypatch.setattr(ai_service, 'generate_test', generate)
    queue = PostgresQueue(session_factory, 'generation-audio')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    response = await client.post(course.generate_test_path, json={'num_questions': 3}, headers=teacher.headers)
    assert response.status_code == 201, response.text
    assert calls[0]['material_content'] == 'Python variables. Functions return values.'


@requires_worker
async def test_corrupt_same_size_cache_can_be_rebuilt_without_duplicate_text(
    audio, client, session_factory, fake_recognizer
):
    teacher, course, file_id, _ = audio
    queue = PostgresQueue(session_factory, 'corrupt-audio')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    text = await material_transcript(session_factory, course)
    async with session_factory() as db:
        artifact = await db.scalar(select(TranscriptionArtifact))
    path = transcript_path(settings.PROCESSED_DIR, artifact.relative_path)
    original = path.read_bytes()
    path.write_bytes(original.replace(b'Python', b'Broken'))
    assert path.stat().st_size == artifact.size_bytes
    url = f'/api/files/{file_id}/transcription'
    assert (await client.get(url + '/result', headers=teacher.headers)).status_code == 409
    assert (await client.post(url, headers=teacher.headers)).json()['status'] == 'pending'
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    assert await material_transcript(session_factory, course) == text
    assert len(fake_recognizer) == 2


@requires_worker
async def test_one_file_finishes_for_multiple_materials_in_one_publication(
    audio, client, session_factory, fake_recognizer, create_course_with_material
):
    teacher, first, file_id, _ = audio
    second = await create_course_with_material(teacher, material_type='video', text_content=None)
    assert (await client.post(attachment_path(second), json=[file_id], headers=teacher.headers)).status_code == 200
    queue = PostgresQueue(session_factory, 'multiple-materials')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    assert await material_transcript(session_factory, first) == await material_transcript(session_factory, second)
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(MaterialTranscription)) == 2
    assert len(fake_recognizer) == 1


@requires_worker
async def test_shared_account_can_only_read_transcript_on_source_domain(client, create_user, session_factory, fake_recognizer):
    teacher = await create_user('teacher')
    admin = await create_user('admin')
    org = await client.post('/api/admin/tenants', headers=admin.headers,
                            json={'name': 'Audio school', 'hostname': 'audio.example'})
    assert org.status_code == 201
    tenant = org.json()['id']
    grant = await client.put(f'/api/admin/tenants/{tenant}/members/{teacher.id}',
                             headers=admin.headers, json={'role': 'teacher'})
    assert grant.status_code == 200
    headers = {**teacher.headers, 'Host': 'audio.example'}
    source = await client.post('/api/teacher/files/upload', headers=headers,
                               files={'file': ('lecture.wav', wav_bytes(), 'audio/wav')})
    assert source.status_code == 201
    url = f"/api/files/{source.json()['id']}/transcription"
    queued = await client.post(url, headers=headers)
    assert queued.status_code == 202
    queue = PostgresQueue(session_factory, 'school-transcriber')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    assert (await client.get(url + '/result', headers=headers)).status_code == 200
    for suffix in ('', '/result', '/subtitles.vtt'):
        assert (await client.get(url + suffix, headers=teacher.headers)).status_code == 404
    async with session_factory() as db:
        artifact = await db.scalar(select(TranscriptionArtifact))
        assert artifact.tenant_id == tenant

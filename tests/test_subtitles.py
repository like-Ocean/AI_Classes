from pathlib import Path

import pytest
from sqlalchemy import func, select

from core.config import settings
from helpers.transcriptions.subtitle_helper import render_subtitles
from helpers.transcriptions.transcription_helper import TranscriptionDocument, transcript_path
from models import Job, JobAttempt, TranscriptionArtifact
from tests.test_transcriptions import audio as audio, fake_recognizer as fake_recognizer
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.queue import PostgresQueue
    from worker.runtime import Worker


def document(segments, duration=3601):
    return TranscriptionDocument(language='ru', duration_seconds=duration, segments=segments)


@pytest.mark.parametrize('subtitle_format,separator,prefix', [('srt', ',', ''), ('vtt', '.', 'WEBVTT\n\n')])
async def test_timestamp_rounding_carries_across_seconds_minutes_and_hours(subtitle_format, separator, prefix):
    transcript = document([
        {'start': 0.0005, 'end': 59.9995, 'text': 'First'},
        {'start': 59.9995, 'end': 3599.9995, 'text': 'Second'},
    ])
    assert render_subtitles(transcript, subtitle_format) == (
        prefix + f'1\n00:00:00{separator}001 --> 00:01:00{separator}000\nFirst\n\n'
        f'2\n00:01:00{separator}000 --> 01:00:00{separator}000\nSecond\n\n'
    )


@pytest.mark.parametrize('subtitle_format', ['srt', 'vtt'])
async def test_cues_preserve_unicode_but_cannot_inject_markup_or_extra_cues(subtitle_format):
    transcript = document([{'start': 0, 'end': 2, 'text': '\ufeff<b>Привет</b> & мир\r\n\r\n00:00:01.000 --> 00:00:02.000\r\n\x1bNOTE'}])
    result = render_subtitles(transcript, subtitle_format)
    assert '&lt;b&gt;Привет&lt;/b&gt; &amp; мир\n00:00:01.000 --&gt; 00:00:02.000\nNOTE' in result
    assert result.count(' --> ') == 1
    assert '<b>' not in result and '\r' not in result and '\x1b' not in result and '\ufeff' not in result


@pytest.mark.parametrize('subtitle_format,prefix', [('srt', ''), ('vtt', 'WEBVTT\n\n')])
async def test_empty_and_zero_length_cues_are_skipped_without_renumbering_gaps(subtitle_format, prefix):
    transcript = document([
        {'start': 0, 'end': 0, 'text': 'Zero'},
        {'start': 0.0001, 'end': 0.0002, 'text': 'Below timestamp precision'},
        {'start': 1, 'end': 2, 'text': ' \r\n\t '},
        {'start': 2, 'end': 3, 'text': 'Kept'},
    ])
    result = render_subtitles(transcript, subtitle_format)
    assert result.startswith(prefix + '1\n')
    assert result.count(' --> ') == 1 and 'Kept' in result
    assert 'Zero' not in result and 'Below' not in result
    assert render_subtitles(document([], 0), subtitle_format) == prefix


async def test_end_is_clipped_to_audio_duration():
    transcript = document([
        {'start': 1, 'end': 3.05, 'text': 'Kept'},
        {'start': 3.01, 'end': 3.05, 'text': 'Outside actual audio'},
    ], duration=3)
    assert render_subtitles(transcript, 'vtt') == 'WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\nKept\n\n'


@pytest.mark.parametrize('subtitle_format,mime,separator', [
    ('srt', 'application/x-subrip', ','), ('vtt', 'text/vtt', '.'),
])
@requires_worker
async def test_private_export_links_and_downloads_reuse_existing_transcription(
    subtitle_format, mime, separator, audio, fake_recognizer, client, session_factory, create_user, enroll_student
):
    teacher, course, file_id, task_id = audio
    student, stranger = await create_user('student'), await create_user('teacher')
    await enroll_student(student, teacher, course.course_id)
    url = f'/api/files/{file_id}/transcription/subtitles.{subtitle_format}'
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=stranger.headers)).status_code == 403
    assert (await client.get(url, headers=teacher.headers)).status_code == 404
    queue = PostgresQueue(session_factory, 'subtitle-test')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    status = (await client.get(f'/api/files/{file_id}/transcription', headers=student.headers)).json()
    assert status['result'][f'{subtitle_format}_url'] == url
    paths_before = set(Path(settings.PROCESSED_DIR).rglob('*'))
    response = await client.get(url, headers=student.headers)
    assert response.status_code == 200, response.text
    assert response.headers['content-type'] == mime + '; charset=utf-8'
    assert response.headers['cache-control'] == 'private, no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['content-disposition'] == f'inline; filename="transcription-{file_id}.{subtitle_format}"'
    assert f'00:00:00{separator}000 --> 00:00:01{separator}000' in response.text
    assert 'Python variables.' in response.text
    download = await client.get(url + '?download=true', headers=student.headers)
    assert download.content == response.content
    assert download.headers['content-disposition'].startswith('attachment;')
    assert download.headers['cache-control'] == 'private, no-store'
    assert len(fake_recognizer) == 1
    assert set(Path(settings.PROCESSED_DIR).rglob('*')) == paths_before
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 1
        assert await db.scalar(select(func.count()).select_from(JobAttempt)) == 1
        assert (await db.get(Job, task_id)).status == 'done'
    assert (await client.get(url, headers=stranger.headers)).status_code == 403
    # No stale file URL may retain course access after the student is removed.
    removed = await client.delete(f'/api/teacher/courses/{course.course_id}/students/{student.id}', headers=teacher.headers)
    assert removed.status_code == 200, removed.text
    assert (await client.get(url, headers=student.headers)).status_code == 403


@pytest.mark.parametrize('subtitle_format', ['srt', 'vtt'])
@requires_worker
async def test_export_checks_cached_content_integrity(subtitle_format, audio, fake_recognizer, client, session_factory):
    teacher, _, file_id, _ = audio
    queue = PostgresQueue(session_factory, 'corrupt-subtitle-test')
    await Worker(queue).execute(await queue.claim(('audio.transcribe',)))
    async with session_factory() as db:
        artifact = await db.scalar(select(TranscriptionArtifact))
    path = transcript_path(settings.PROCESSED_DIR, artifact.relative_path)
    path.write_bytes(path.read_bytes().replace(b'Python', b'Broken'))
    response = await client.get(f'/api/files/{file_id}/transcription/subtitles.{subtitle_format}', headers=teacher.headers)
    assert response.status_code == 409
    assert 'Broken' not in response.text
    assert len(fake_recognizer) == 1


@pytest.mark.parametrize('subtitle_format,expected', [('srt', ''), ('vtt', 'WEBVTT\n\n')])
@requires_worker
async def test_silent_audio_returns_valid_empty_export(subtitle_format, expected, audio, client, session_factory):
    from worker.helpers.transcriptions.storage_helper import persist_transcript
    from contracts.media_jobs import TranscriptionPayload
    teacher, _, file_id, _ = audio

    async def silent(data, factory, config):
        return persist_transcript(config.PROCESSED_DIR, TranscriptionPayload.model_validate(data), document([], 1))

    queue = PostgresQueue(session_factory, 'silent-subtitle-test')
    await Worker(queue, handlers={'audio.transcribe': silent}).execute(await queue.claim(('audio.transcribe',)))
    response = await client.get(f'/api/files/{file_id}/transcription/subtitles.{subtitle_format}', headers=teacher.headers)
    assert response.status_code == 200 and response.text == expected


async def test_export_rejects_unknown_format(audio, client):
    teacher, _, file_id, _ = audio
    response = await client.get(f'/api/files/{file_id}/transcription/subtitles.ass', headers=teacher.headers)
    assert response.status_code == 422

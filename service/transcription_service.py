import asyncio
import hashlib
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from uuid import uuid4

from contracts.media_jobs import TranscriptionPayload
from core.config import settings
from helpers.jobs.response_helper import job_response
from contracts.media_results import apply_text
from helpers.transcriptions.subtitle_helper import render_subtitles
from helpers.transcriptions.storage_helper import read_document
from helpers.transcriptions.transcription_helper import (
    is_media, transcript_available, transcript_path, transcription_key, transcription_profile, transcription_result,
)
from models import File, Job, TranscriptionArtifact
from service.file_access_service import get_downloadable_file, require_file_attachment_access


def _require_media(file):
    if not is_media(file.original_filename):
        raise HTTPException(415, 'Only supported audio/video files can be transcribed')


def _key(file):
    return transcription_key(file.id, file.file_hash, file.file_size, transcription_profile(settings))


async def _artifact(file, db):
    return await db.scalar(select(TranscriptionArtifact).where(
        TranscriptionArtifact.source_file_id == file.id, TranscriptionArtifact.source_hash == file.file_hash,
        TranscriptionArtifact.source_size == file.file_size, TranscriptionArtifact.profile == transcription_profile(settings),
    ))


async def enqueue_transcription(file_id, user, db, *, commit=True):
    file = await db.scalar(select(File).where(File.id == file_id).with_for_update())
    if file is None:
        raise HTTPException(404, 'File not found')
    await require_file_attachment_access(file, user, db)
    _require_media(file)
    statement = insert(Job).values(
        id=uuid4(), idempotency_key=_key(file), file_id=file.id, created_by=user.id,
        **TranscriptionPayload(file_id=file.id, expected_hash=file.file_hash, expected_size=file.file_size,
                 profile=transcription_profile(settings)).job_fields(), max_attempts=settings.WORKER_MAX_ATTEMPTS,
    ).on_conflict_do_nothing(index_elements=[Job.idempotency_key]).returning(Job)
    job = await db.scalar(statement)
    if job is None:
        job = await db.scalar(select(Job).where(Job.idempotency_key == _key(file)).with_for_update())
    if job.status == 'done':
        artifact = await _artifact(file, db)
        valid = artifact is not None and transcript_available(artifact, settings.PROCESSED_DIR)
        if valid:
            try:
                await asyncio.to_thread(_read, artifact)
            except Exception:
                valid = False
        if not valid:
            await db.execute(delete(TranscriptionArtifact).where(TranscriptionArtifact.job_id == job.id))
            now = await db.scalar(select(func.clock_timestamp()))
            job.status, job.available_at, job.updated_at = 'pending', now, now
            job.max_attempts = job.attempts + settings.WORKER_MAX_ATTEMPTS
            job.finished_at = job.started_at = job.result = job.error = job.error_code = None
    await db.flush()
    if commit:
        await db.commit()
    return job_response(job)


async def transcription_status(file_id, user, db):
    file = await get_downloadable_file(file_id, user, db)
    _require_media(file)
    job = await db.scalar(select(Job).where(Job.idempotency_key == _key(file)))
    artifact = await _artifact(file, db)
    available = artifact is not None and transcript_available(artifact, settings.PROCESSED_DIR)
    status = job.status if job else 'not_requested'
    error_code, error = (job.error_code, job.error) if job else (None, None)
    if status == 'done' and not available:
        status, error_code, error = 'failed', 'cache_missing', 'Cached transcription is missing; request transcription again'
    return {'file_id': file.id, 'task_id': str(job.id) if job else None, 'status': status,
            'source_url': f'/api/files/{file.id}/download', 'error_code': error_code, 'error': error,
            'result': transcription_result(artifact) if available and status == 'done' else None}


def _read(artifact):
    path = transcript_path(settings.PROCESSED_DIR, artifact.relative_path)
    document = read_document(path, settings)
    if hashlib.sha256(path.read_bytes()).hexdigest() != artifact.sha256:
        raise ValueError('Transcription checksum mismatch')
    return document


async def get_transcription(file_id, user, db):
    file = await get_downloadable_file(file_id, user, db)
    _require_media(file)
    artifact = await _artifact(file, db)
    if artifact is None or not transcript_available(artifact, settings.PROCESSED_DIR):
        raise HTTPException(404, 'Transcription is not available; check its status')
    try:
        return await asyncio.to_thread(_read, artifact)
    except Exception:
        raise HTTPException(409, 'Cached transcription is invalid; request transcription again') from None


async def apply_cached_transcription(material, file, db):
    artifact = await _artifact(file, db)
    if artifact is not None and transcript_available(artifact, settings.PROCESSED_DIR):
        try:
            document = await asyncio.to_thread(_read, artifact)
        except Exception:
            return
        await apply_text(db, file.id, [material.id], document.text, artifact.id)


async def get_subtitles(file_id, subtitle_format, user, db):
    document = await get_transcription(file_id, user, db)
    return await asyncio.to_thread(render_subtitles, document, subtitle_format)

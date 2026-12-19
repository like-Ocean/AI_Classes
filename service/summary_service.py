import asyncio
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from AI.ai_service import AIService, AIServiceError
from contracts.media_jobs import SummaryPayload
from core.config import settings
from helpers.jobs.job_helper import TaskError
from helpers.jobs.response_helper import job_response
from helpers.summaries.source_helper import read_source
from helpers.summaries.storage_helper import read_summary
from helpers.summaries.summary_helper import provider_model, split_transcription, summary_available, summary_key, summary_profile, summary_result
from helpers.transcriptions.transcription_helper import transcription_profile
from helpers.tenants.context import require_summary
from models import File, Job, LectureSummaryArtifact, TranscriptionArtifact
from service.file_access_service import get_downloadable_file, require_file_attachment_access


async def _transcription(file, db, *, lock=False):
    statement = select(TranscriptionArtifact).where(
        TranscriptionArtifact.source_file_id == file.id, TranscriptionArtifact.source_hash == file.file_hash,
        TranscriptionArtifact.source_size == file.file_size, TranscriptionArtifact.profile == transcription_profile(settings))
    if lock:
        statement = statement.with_for_update()
    return await db.scalar(statement)


def _key(transcription):
    return summary_key(transcription.id, transcription.sha256, summary_profile(settings))


async def _artifact(transcription, db):
    return await db.scalar(select(LectureSummaryArtifact).where(
        LectureSummaryArtifact.transcription_id == transcription.id,
        LectureSummaryArtifact.transcription_sha256 == transcription.sha256,
        LectureSummaryArtifact.profile == summary_profile(settings)))


def _require_ai():
    try:
        AIService(settings)._connection()
        if not 0 < len(provider_model(settings)) <= 255:
            raise AIServiceError('Invalid model')
    except AIServiceError:
        raise HTTPException(503, 'AI summary provider is not configured') from None


async def enqueue_summary(file_id, user, db):
    await require_summary(db)
    file = await db.scalar(select(File).where(File.id == file_id).with_for_update())
    if file is None:
        raise HTTPException(404, 'File not found')
    await require_file_attachment_access(file, user, db)
    transcription = await _transcription(file, db, lock=True)
    if transcription is None:
        raise HTTPException(409, 'A completed transcription is required before requesting a summary')
    try:
        document = await asyncio.to_thread(read_source, transcription, settings)
        split_transcription(document, settings)
    except TaskError as error:
        raise HTTPException(413 if error.code == 'summary_limit' else 409, str(error)) from None
    except (OSError, ValueError):
        raise HTTPException(409, 'Source transcription is invalid; request transcription again') from None
    job = await db.scalar(select(Job).where(Job.idempotency_key == _key(transcription)).with_for_update())
    if job is None:
        _require_ai()
        statement = insert(Job).values(
            id=uuid4(), idempotency_key=_key(transcription), file_id=file.id, created_by=user.id,
            **SummaryPayload(file_id=file.id, transcription_id=str(transcription.id),
                     transcription_sha256=transcription.sha256, profile=summary_profile(settings)).job_fields(),
            max_attempts=settings.WORKER_MAX_ATTEMPTS,
        ).on_conflict_do_nothing(index_elements=[Job.idempotency_key]).returning(Job)
        job = await db.scalar(statement)
        if job is None:
            job = await db.scalar(select(Job).where(Job.idempotency_key == _key(transcription)).with_for_update())
    if job.status == 'done':
        artifact = await _artifact(transcription, db)
        valid = artifact is not None and summary_available(artifact, settings.PROCESSED_DIR)
        if valid:
            try:
                await asyncio.to_thread(read_summary, artifact, settings.PROCESSED_DIR, settings)
            except (OSError, ValueError):
                valid = False
        if not valid:
            _require_ai()
            await db.execute(delete(LectureSummaryArtifact).where(LectureSummaryArtifact.job_id == job.id))
            now = await db.scalar(select(func.clock_timestamp()))
            job.status, job.available_at, job.updated_at = 'pending', now, now
            job.max_attempts = job.attempts + settings.WORKER_MAX_ATTEMPTS
            job.finished_at = job.started_at = job.result = job.error = job.error_code = None
    await db.commit()
    return job_response(job)


async def summary_status(file_id, user, db):
    file = await get_downloadable_file(file_id, user, db)
    transcription = await _transcription(file, db)
    job = await db.scalar(select(Job).where(Job.idempotency_key == _key(transcription))) if transcription else None
    artifact = await _artifact(transcription, db) if transcription else None
    status = job.status if job else 'not_requested'
    error_code, error = (job.error_code, job.error) if job else (None, None)
    available = artifact is not None and summary_available(artifact, settings.PROCESSED_DIR)
    if status == 'done' and not available:
        status, error_code, error = 'failed', 'cache_missing', 'Cached summary is missing; request summary again'
    return {'file_id': file.id, 'transcription_id': str(transcription.id) if transcription else None,
            'task_id': str(job.id) if job else None, 'status': status,
            'error_code': error_code, 'error': error, 'result': summary_result(artifact) if available and status == 'done' else None}


async def get_summary(file_id, user, db):
    file = await get_downloadable_file(file_id, user, db)
    transcription = await _transcription(file, db)
    artifact = await _artifact(transcription, db) if transcription else None
    if artifact is None or not summary_available(artifact, settings.PROCESSED_DIR):
        raise HTTPException(404, 'Summary is not available; check summary status')
    try:
        return await asyncio.to_thread(read_summary, artifact, settings.PROCESSED_DIR, settings)
    except (OSError, ValueError):
        raise HTTPException(409, 'Cached summary is invalid; request summary again') from None

from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from contracts.media_jobs import PresentationPayload
from core.config import settings
from helpers.jobs.response_helper import job_response
from helpers.presentations.presentation_helper import artifact_available, artifact_path, artifact_result, presentation_key
from models import File, Job, PresentationArtifact
from service.file_access_service import get_downloadable_file, require_file_attachment_access


def _require_pptx(file):
    if Path(file.original_filename).suffix.lower() != '.pptx':
        raise HTTPException(415, 'Only PPTX presentations support PDF conversion')


def _key(file):
    return presentation_key(file.id, file.file_hash, file.file_size, settings.PRESENTATION_CONVERTER_VERSION)


async def _artifact(file, db):
    return await db.scalar(select(PresentationArtifact).where(
        PresentationArtifact.source_file_id == file.id,
        PresentationArtifact.source_hash == file.file_hash,
        PresentationArtifact.source_size == file.file_size,
        PresentationArtifact.converter_version == settings.PRESENTATION_CONVERTER_VERSION,
    ))


async def enqueue_conversion(file_id, user, db, *, commit=True):
    file = await db.scalar(select(File).where(File.id == file_id).with_for_update())
    if file is None:
        raise HTTPException(404, 'File not found')
    await require_file_attachment_access(file, user, db)
    _require_pptx(file)
    statement = insert(Job).values(
        id=uuid4(), idempotency_key=_key(file), file_id=file.id, created_by=user.id,
        **PresentationPayload(file_id=file.id, expected_hash=file.file_hash, expected_size=file.file_size,
                 converter_version=settings.PRESENTATION_CONVERTER_VERSION).job_fields(),
        max_attempts=settings.WORKER_MAX_ATTEMPTS,
    ).on_conflict_do_nothing(index_elements=[Job.idempotency_key]).returning(Job)
    job = await db.scalar(statement)
    if job is None:
        job = await db.scalar(select(Job).where(Job.idempotency_key == _key(file)).with_for_update())
    if job.status == 'done':
        artifact = await _artifact(file, db)
        if artifact is None or not artifact_available(artifact, settings.PROCESSED_DIR):
            await db.execute(delete(PresentationArtifact).where(PresentationArtifact.job_id == job.id))
            now = await db.scalar(select(func.clock_timestamp()))
            job.status, job.available_at, job.updated_at = 'pending', now, now
            job.max_attempts = job.attempts + settings.WORKER_MAX_ATTEMPTS
            job.finished_at = job.started_at = job.result = job.error = job.error_code = None
    await db.flush()
    if commit:
        await db.commit()
    return job_response(job)


async def presentation_status(file_id, user, db):
    file = await get_downloadable_file(file_id, user, db)
    _require_pptx(file)
    job = await db.scalar(select(Job).where(Job.idempotency_key == _key(file)))
    artifact = await _artifact(file, db)
    available = artifact is not None and artifact_available(artifact, settings.PROCESSED_DIR)
    status = job.status if job else 'not_requested'
    error_code, error = (job.error_code, job.error) if job else (None, None)
    if status == 'done' and not available:
        status, error_code, error = 'failed', 'cache_missing', 'Cached PDF is missing; request conversion again'
    return {
        'file_id': file.id, 'task_id': str(job.id) if job else None, 'status': status,
        'source_url': f'/api/files/{file.id}/download', 'error_code': error_code, 'error': error,
        'result': artifact_result(artifact) if available and status == 'done' else None,
    }


async def presentation_pdf(file_id, user, db):
    file = await get_downloadable_file(file_id, user, db)
    _require_pptx(file)
    artifact = await _artifact(file, db)
    if artifact is None or not artifact_available(artifact, settings.PROCESSED_DIR):
        raise HTTPException(404, 'PDF is not available; check presentation status')
    return artifact_path(settings.PROCESSED_DIR, artifact.relative_path)

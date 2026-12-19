import asyncio
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from contracts.media_jobs import DocumentPayload
from contracts.media_results import apply_text
from core.config import settings
from helpers.documents.document_helper import EXTENSIONS, cached_text, key
from helpers.jobs.response_helper import job_response
from models import File, Job
from service.file_access_service import require_file_attachment_access


async def document_source(file_id, user, db, *, lock=False):
    query = select(File).where(File.id == file_id)
    file = await db.scalar(query.with_for_update() if lock else query)
    if file is None:
        raise HTTPException(404, 'File not found')
    await require_file_attachment_access(file, user, db)
    if Path(file.original_filename).suffix.lower() not in EXTENSIONS:
        raise HTTPException(415, 'Unsupported document format')
    return DocumentPayload(file_id=file.id, expected_hash=file.file_hash, expected_size=file.file_size)


async def read_cache(payload, job):
    try:
        return await asyncio.to_thread(cached_text, settings.PROCESSED_DIR, payload, job.result)
    except (OSError, ValueError):
        return None


async def enqueue_document(file_id, user, db, *, material_id=None, commit=True):
    payload = await document_source(file_id, user, db, lock=True)
    job = await db.scalar(insert(Job).values(
        id=uuid4(), file_id=file_id, created_by=user.id, idempotency_key=key(payload),
        **payload.job_fields(), max_attempts=settings.WORKER_MAX_ATTEMPTS,
    ).on_conflict_do_nothing(index_elements=[Job.idempotency_key]).returning(Job))
    if job is None:
        job = await db.scalar(select(Job).where(Job.idempotency_key == key(payload)).with_for_update())
    if job.status == 'done':
        body = await read_cache(payload, job)
        if body is None:
            now = await db.scalar(select(func.clock_timestamp()))
            job.status, job.available_at, job.updated_at = 'pending', now, now
            job.max_attempts = job.attempts + settings.WORKER_MAX_ATTEMPTS
            job.finished_at = job.started_at = job.result = None
        elif material_id is not None:
            await apply_text(db, file_id, [material_id], body)
    if commit:
        await db.commit()
    return job_response(job)


async def get_document(file_id, user, db, *, result=False):
    payload = await document_source(file_id, user, db)
    job = await db.scalar(select(Job).where(Job.idempotency_key == key(payload)))
    if job is None:
        raise HTTPException(404, 'Extraction has not been requested')
    body = await read_cache(payload, job) if job.status == 'done' else None
    if not result:
        status = job_response(job)
        if job.status == 'done' and not body:
            status.status, status.result = 'failed', None
            status.error_code, status.error = 'cache_missing', 'Request document extraction again'
        return status
    if not body:
        raise HTTPException(409, 'Document text unavailable')
    return body

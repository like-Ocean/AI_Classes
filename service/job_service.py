import asyncio
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from contracts.media_jobs import FileInspectPayload
from core.config import settings
from helpers.jobs.response_helper import job_response
from helpers.jobs.storage_helper import storage_status
from helpers.tenants.context import require_summary
from models import File, Job, JobAttempt, Role, WorkerHeartbeat
from models.common import RoleType
from service.file_access_service import get_downloadable_file, require_file_attachment_access


async def enqueue_file_inspection(file_id, current_teacher, db):
    file = await db.scalar(select(File).where(File.id == file_id).with_for_update())
    if file is None:
        raise HTTPException(404, 'File not found')
    await require_file_attachment_access(file, current_teacher, db)
    key = f'file.inspect:v1:{file.id}:{file.file_hash}:{file.file_size}'
    statement = insert(Job).values(
        id=uuid4(), idempotency_key=key, file_id=file.id, created_by=current_teacher.id,
        **FileInspectPayload(file_id=file.id, expected_hash=file.file_hash, expected_size=file.file_size).job_fields(),
        max_attempts=settings.WORKER_MAX_ATTEMPTS,
    ).on_conflict_do_nothing(index_elements=[Job.idempotency_key]).returning(Job)
    job = await db.scalar(statement)
    if job is None:
        job = await db.scalar(select(Job).where(Job.idempotency_key == key))
    await db.commit()
    await db.refresh(job)
    return job_response(job)


async def authorized_job(task_id, current_teacher, db, *, write=False):
    job = await db.get(Job, task_id)
    if job is None:
        raise HTTPException(404, 'Task not found')
    role = await db.scalar(select(Role.name).where(Role.id == current_teacher.active_role_id))
    if role == RoleType.admin:
        return job
    if job.file_id is not None:
        file = await get_downloadable_file(job.file_id, current_teacher, db)
        if write:
            await require_file_attachment_access(file, current_teacher, db)
        return job
    if job.created_by == current_teacher.id:
        return job
    raise HTTPException(403, 'You do not have access to this task')


async def get_job(task_id, current_teacher, db):
    return job_response(await authorized_job(task_id, current_teacher, db))


async def retry_job(task_id, current_teacher, db):
    await authorized_job(task_id, current_teacher, db, write=True)
    job = await db.scalar(select(Job).where(Job.id == task_id).with_for_update().execution_options(populate_existing=True))
    if job is None:
        raise HTTPException(404, 'Task not found')
    if job.type == 'lecture.summary':
        await require_summary(db)
    if job.status != 'failed':
        raise HTTPException(409, 'Only failed tasks can be retried')
    if job.file_id is None:
        raise HTTPException(404, 'Task file no longer exists')
    now = await db.scalar(select(func.clock_timestamp()))
    job.status, job.available_at, job.updated_at = 'pending', now, now
    job.max_attempts = job.attempts + settings.WORKER_MAX_ATTEMPTS
    job.finished_at = job.started_at = None
    job.error = job.error_code = None
    job.result = None
    await db.commit()
    return job_response(job)


async def queue_metrics(db):
    now = await db.scalar(select(func.clock_timestamp()))
    counts = dict((await db.execute(select(Job.status, func.count()).group_by(Job.status))).all())
    statuses = {status: counts.get(status, 0) for status in ('pending', 'processing', 'done', 'failed')}
    due = await db.scalar(select(func.count(Job.id)).where(Job.status == 'pending', Job.available_at <= now))
    expired = await db.scalar(select(func.count(Job.id)).where(Job.status == 'processing', Job.lease_expires_at <= now))
    oldest = await db.scalar(select(func.min(Job.created_at)).where(Job.status == 'pending'))
    attempts_since = now - timedelta(days=1)
    p95 = await db.scalar(select(func.percentile_cont(0.95).within_group(JobAttempt.duration_ms)).where(
        JobAttempt.status == 'done', JobAttempt.finished_at >= attempts_since))
    failed_attempts = await db.scalar(select(func.count(JobAttempt.id)).where(
        JobAttempt.status == 'failed', JobAttempt.finished_at >= attempts_since))
    workers = (await db.scalars(select(WorkerHeartbeat).where(
        WorkerHeartbeat.is_running.is_(True),
        WorkerHeartbeat.last_seen_at > now - timedelta(seconds=settings.WORKER_LEASE_SECONDS),
    ).order_by(WorkerHeartbeat.id))).all()
    return {
        'statuses': statuses, 'queue_depth': statuses['pending'], 'ready_jobs': due,
        'expired_leases': expired, 'oldest_pending_age_seconds': (now - oldest).total_seconds() if oldest else 0,
        'successful_attempt_p95_ms_24h': float(p95) if p95 is not None else None,
        'failed_attempts_24h': failed_attempts, 'active_workers': len(workers),
        'workers': [{'id': worker.id, 'concurrency': worker.concurrency, 'last_seen_at': worker.last_seen_at} for worker in workers],
        'storage': await asyncio.to_thread(storage_status, settings.UPLOAD_DIR),
    }

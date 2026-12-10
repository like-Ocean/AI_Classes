from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert

from models import Job

SCHEDULE_LOCK = 719202615


async def enqueue_cleanup(session_factory, config):
    if not config.STORAGE_CLEANUP_ENABLED:
        return
    async with session_factory() as db:
        async with db.begin():
            await db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': SCHEDULE_LOCK})
            pending = await db.scalar(select(Job.id).where(
                Job.type == 'storage.cleanup', Job.status.in_(('pending', 'processing'))).limit(1))
            if pending is not None:
                return
            now = await db.scalar(select(func.clock_timestamp()))
            latest = await db.scalar(select(func.max(Job.created_at)).where(Job.type == 'storage.cleanup'))
            if latest and now - latest < timedelta(seconds=config.STORAGE_CLEANUP_INTERVAL_SECONDS):
                return
            bucket = int(now.timestamp()) // config.STORAGE_CLEANUP_INTERVAL_SECONDS
            await db.execute(insert(Job).values(
                id=uuid4(), type='storage.cleanup', payload={}, idempotency_key=f'storage.cleanup:v1:{bucket}',
                max_attempts=config.WORKER_MAX_ATTEMPTS,
            ).on_conflict_do_nothing(index_elements=[Job.idempotency_key]))

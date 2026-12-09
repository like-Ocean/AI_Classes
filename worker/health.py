import asyncio
import socket
from datetime import timedelta
from sqlalchemy import func, select
from core.config import settings
from models import WorkerHeartbeat
from .database import worker_database


async def healthy():
    engine, session_factory = worker_database()
    try:
        async with session_factory() as db:
            return await db.scalar(select(WorkerHeartbeat.id).where(
                WorkerHeartbeat.id == (settings.WORKER_ID or socket.gethostname()),
                WorkerHeartbeat.is_running.is_(True),
                WorkerHeartbeat.last_seen_at > func.clock_timestamp() - timedelta(seconds=settings.WORKER_LEASE_SECONDS),
            )) is not None
    finally:
        await engine.dispose()


if __name__ == '__main__':
    try:
        ready = asyncio.run(healthy())
    except Exception:
        ready = False
    print('Worker healthy' if ready else 'Worker not ready')
    raise SystemExit(0 if ready else 1)

from pathlib import Path
import asyncio
import hashlib
import os
import signal
import sys
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update

from core.config import settings
from helpers.jobs.job_helper import TaskError
from models import File, Job, JobAttempt, WorkerHeartbeat
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.queue import PostgresQueue
    from worker.runtime import Worker


@pytest.fixture
async def queued(client, create_user, make_file, db_session):
    owner = await create_user('teacher')
    file = await make_file(b'worker test data')
    file.uploaded_by = owner.id
    await db_session.commit()
    response = await client.post(f'/api/jobs/files/{file.id}/inspect', headers=owner.headers)
    assert response.status_code == 202, response.text
    return owner, file, UUID(response.json()['task_id'])


@pytest.fixture
def queue_factory(session_factory):
    def factory(worker_id='test-worker', **changes):
        return PostgresQueue(session_factory, worker_id, settings.model_copy(update=changes))
    return factory


async def state(session_factory, task_id):
    async with session_factory() as db:
        return await db.get(Job, task_id)


async def make_due(session_factory, task_id):
    async with session_factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(available_at=func.clock_timestamp() - timedelta(seconds=1)))
        await db.commit()


async def expire(session_factory, task_id):
    async with session_factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1)))
        await db.commit()


async def test_duplicate_enqueue_is_idempotent_under_concurrency(queued, client, session_factory):
    owner, file, task_id = queued
    replies = await asyncio.gather(*[
        client.post(f'/api/jobs/files/{file.id}/inspect', headers=owner.headers) for _ in range(5)
    ])
    assert all(reply.status_code == 202 and reply.json()['task_id'] == str(task_id) for reply in replies)
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 1
        assert await db.scalar(select(func.count()).select_from(JobAttempt)) == 0


async def test_task_permissions_and_metrics(queued, client, create_user):
    owner, file, task_id = queued
    stranger = await create_user('teacher')
    student = await create_user('student')
    admin = await create_user('admin')
    for user in (stranger, student):
        assert (await client.post(f'/api/jobs/files/{file.id}/inspect', headers=user.headers)).status_code == 403
        assert (await client.get(f'/api/jobs/{task_id}', headers=user.headers)).status_code == 403
        assert (await client.get('/api/jobs/metrics', headers=user.headers)).status_code == 403
    assert (await client.get(f'/api/jobs/{task_id}')).status_code == 401
    assert (await client.get(f'/api/jobs/{uuid4()}', headers=owner.headers)).status_code == 404
    assert (await client.get(f'/api/jobs/{task_id}', headers=admin.headers)).status_code == 200
    metrics = await client.get('/api/jobs/metrics', headers=admin.headers)
    assert metrics.status_code == 200, metrics.text
    assert metrics.json()['queue_depth'] == 1 and metrics.json()['ready_jobs'] == 1
    assert metrics.json()['successful_attempt_p95_ms_24h'] is None


@requires_worker
async def test_inspection_completes_and_results_survive_new_queue_instance(
    queued, queue_factory, session_factory, client, create_user
):
    owner, file, task_id = queued
    queue = queue_factory()
    claimed = await queue.claim(('file.inspect',))
    assert claimed.id == task_id
    await Worker(queue).execute(claimed)
    record = await state(session_factory, task_id)
    assert record.status == 'done' and record.attempts == 1 and record.lease_token is None
    assert record.result == {'file_id': file.id, 'size_bytes': len(b'worker test data'), 'sha256': hashlib.sha256(b'worker test data').hexdigest()}
    assert await queue_factory(worker_id='restarted').claim(('file.inspect',)) is None
    repeated = await client.post(f'/api/jobs/files/{file.id}/inspect', headers=owner.headers)
    assert repeated.json()['task_id'] == str(task_id) and repeated.json()['status'] == 'done'
    admin = await create_user('admin')
    await queue.ping(started=True)
    metrics = (await client.get('/api/jobs/metrics', headers=admin.headers)).json()
    assert metrics['statuses']['done'] == 1 and metrics['active_workers'] == 1
    assert metrics['successful_attempt_p95_ms_24h'] >= 0
    async with session_factory() as db:
        attempt = await db.scalar(select(JobAttempt))
        assert attempt.status == 'done' and attempt.duration_ms >= 0


@requires_worker
async def test_global_concurrency_and_no_double_claim(queued, queue_factory, session_factory):
    _, file, task_id = queued
    async with session_factory() as db:
        for i in range(4):
            db.add(Job(type='file.inspect', file_id=file.id, idempotency_key=f'test:{i}', payload={}))
        await db.commit()
    queues = [queue_factory(worker_id=f'worker-{i}', WORKER_CONCURRENCY=2) for i in range(6)]
    claims = [claim for claim in await asyncio.gather(*[q.claim(('file.inspect',)) for q in queues]) if claim]
    assert len(claims) == 2 and len({claim.id for claim in claims}) == 2
    assert await queues[0].claim(('file.inspect',)) is None
    assert await queues[0].finish(claims[0], {'ok': True})
    assert await queues[1].claim(('file.inspect',)) is not None


@requires_worker
async def test_expired_lease_is_recovered_and_stale_results_rejected(queued, queue_factory, session_factory):
    _, _, task_id = queued
    old = queue_factory(worker_id='old')
    claimed = await old.claim(('file.inspect',))
    await expire(session_factory, task_id)
    assert not await old.heartbeat(claimed)
    assert not await old.finish(claimed, {'stale': True})
    restarted = queue_factory(worker_id='new')
    assert await restarted.claim(('file.inspect',)) is None
    record = await state(session_factory, task_id)
    assert record.status == 'pending' and record.error_code == 'worker_lost'
    await make_due(session_factory, task_id)
    fresh = await restarted.claim(('file.inspect',))
    assert fresh.id == task_id and fresh.number == 2 and fresh.token != claimed.token
    assert not await old.finish(claimed, {'stale': True})
    assert not await old.fail(claimed, 'handler_error')
    await Worker(restarted).execute(fresh)
    async with session_factory() as db:
        attempts = (await db.scalars(select(JobAttempt).order_by(JobAttempt.number))).all()
        assert [attempt.status for attempt in attempts] == ['failed', 'done']
        assert attempts[0].error_code == 'worker_lost'


@requires_worker
async def test_heartbeat_extends_lease(queued, queue_factory, session_factory):
    _, _, task_id = queued
    queue = queue_factory()
    claim = await queue.claim(('file.inspect',))
    before = (await state(session_factory, task_id)).lease_expires_at
    assert await queue.heartbeat(claim)
    assert (await state(session_factory, task_id)).lease_expires_at > before


@requires_worker
async def test_retry_backoff_attempt_limit_and_manual_retry(queued, queue_factory, session_factory, client):
    owner, _, task_id = queued
    queue = queue_factory()
    for number in range(1, settings.WORKER_MAX_ATTEMPTS + 1):
        claim = await queue.claim(('file.inspect',))
        assert claim.number == number
        assert await queue.fail(claim, 'file_io')
        record = await state(session_factory, task_id)
        if number < settings.WORKER_MAX_ATTEMPTS:
            assert record.status == 'pending' and record.available_at > record.updated_at
            assert await queue.claim(('file.inspect',)) is None
            await make_due(session_factory, task_id)
    assert record.status == 'failed' and record.finished_at is not None
    response = await client.post(f'/api/jobs/{task_id}/retry', headers=owner.headers)
    assert response.status_code == 202 and response.json()['attempts'] == settings.WORKER_MAX_ATTEMPTS
    assert (await client.post(f'/api/jobs/{task_id}/retry', headers=owner.headers)).status_code == 409
    claim = await queue.claim(('file.inspect',))
    await Worker(queue).execute(claim)
    assert (await state(session_factory, task_id)).status == 'done'


@pytest.mark.parametrize('mode,code', [('missing', 'file_missing'), ('contents', 'file_integrity'), ('outside', 'invalid_file_path')])
@requires_worker
async def test_file_failures_are_permanent(mode, code, queued, queue_factory, session_factory, tmp_path):
    _, file, task_id = queued
    from pathlib import Path
    if mode == 'missing':
        Path(file.file_path).unlink()
    elif mode == 'contents':
        Path(file.file_path).write_bytes(b'changed')
    else:
        external = tmp_path / 'outside.txt'
        external.write_bytes(b'worker test data')
        async with session_factory() as db:
            await db.execute(update(File).where(File.id == file.id).values(file_path=str(external)))
            await db.commit()
    queue = queue_factory()
    await Worker(queue).execute(await queue.claim(('file.inspect',)))
    record = await state(session_factory, task_id)
    assert record.status == 'failed' and record.error_code == code and record.attempts == 1
    assert file.file_path not in record.error


@requires_worker
async def test_unknown_handler_is_not_claimed(queued, queue_factory):
    assert await queue_factory().claim(('not-registered',)) is None


@requires_worker
async def test_timeout_and_generic_error_are_sanitized(queued, queue_factory, session_factory):
    _, _, task_id = queued
    async def slow(*args):
        await asyncio.sleep(10)
    queue = queue_factory(WORKER_JOB_TIMEOUT=1)
    await Worker(queue, {'file.inspect': slow}).execute(await queue.claim(('file.inspect',)))
    assert (await state(session_factory, task_id)).error_code == 'timeout'
    await make_due(session_factory, task_id)
    async def broken(*args):
        raise RuntimeError('private path / secret key')
    await Worker(queue, {'file.inspect': broken}).execute(await queue.claim(('file.inspect',)))
    record = await state(session_factory, task_id)
    assert record.error_code == 'handler_error' and 'secret' not in record.error


async def wait_until(predicate, timeout=10):
    async with asyncio.timeout(timeout):
        while True:
            result = await predicate()
            if result:
                return result
            await asyncio.sleep(0.05)


@requires_worker
async def test_graceful_shutdown_releases_inflight_job(queued, queue_factory, session_factory):
    _, _, task_id = queued
    started = asyncio.Event()
    async def slow(*args):
        started.set()
        await asyncio.sleep(60)
    queue = queue_factory(WORKER_SHUTDOWN_GRACE=1)
    stop = asyncio.Event()
    running = asyncio.create_task(Worker(queue, {'file.inspect': slow}).run(stop))
    try:
        await asyncio.wait_for(started.wait(), 5)
        stop.set()
        await asyncio.wait_for(running, 5)
        record = await state(session_factory, task_id)
        assert record.status == 'pending' and record.error_code == 'worker_shutdown'
        async with session_factory() as db:
            assert not (await db.get(WorkerHeartbeat, 'test-worker')).is_running
    finally:
        stop.set()
        if not running.done():
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)


@requires_worker
async def test_hard_kill_and_restart_recover_task(queued, session_factory, upload_dir):
    _, _, task_id = queued
    env = dict(os.environ, WORKER_ID='crashed-worker', WORKER_LEASE_SECONDS='15', WORKER_POLL_SECONDS='0.1',
               WORKER_RETRY_BASE_SECONDS='1', UPLOAD_DIR=str(upload_dir))
    # Run against the fixture's database and import packages from the worker checkout.
    database = session_factory.kw['bind'].url
    env.update(DB_NAME=database.database, DB_USER=database.username, DB_PASSWORD=database.password or '',
               DB_HOST=database.host or '127.0.0.1', DB_PORT=str(database.port or 5432),
               STORAGE_CLEANUP_ENABLED='false')
    worker_dir = Path(worker_root).resolve()
    script = '''
import asyncio, signal
from core.config import settings
from worker.database import worker_database
from worker.queue import PostgresQueue
from worker.runtime import Worker
async def slow(*args):
    await asyncio.sleep(60)
async def main():
    engine, factory = worker_database()
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    try:
        await Worker(PostgresQueue(factory, settings.WORKER_ID), {'file.inspect': slow}).run(stop)
    finally:
        await engine.dispose()
asyncio.run(main())
'''
    first = second = None
    try:
        first = await asyncio.create_subprocess_exec(sys.executable, '-c', script, env=env, cwd=worker_dir,
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        async def processing():
            job = await state(session_factory, task_id)
            return job if job.status == 'processing' else None
        job = await wait_until(processing)
        first.kill()
        await first.wait()
        # Wait for the actual committed lease to expire; do not rewrite queue state.
        from core.time_utils import utcnow
        await asyncio.sleep(max(0, (job.lease_expires_at - utcnow()).total_seconds()) + 0.1)
        second = await asyncio.create_subprocess_exec(sys.executable, '-m', 'worker', cwd=worker_dir,
            env={**env, 'WORKER_ID': 'restarted-worker'}, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        async def completed():
            job = await state(session_factory, task_id)
            return job if job.status == 'done' else None
        result = await wait_until(completed)
        assert result.attempts == 2 and result.result['sha256']
        async with session_factory() as db:
            attempts = (await db.scalars(select(JobAttempt).where(JobAttempt.job_id == task_id)
                                        .order_by(JobAttempt.number))).all()
            assert [attempt.error_code for attempt in attempts] == ['worker_lost', None]
            assert [attempt.status for attempt in attempts] == ['failed', 'done']
    finally:
        for process in (first, second):
            if process is not None and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 10)
                except TimeoutError:
                    process.kill()
                    await process.wait()


@requires_worker
async def test_runtime_discards_result_when_heartbeat_is_lost(queued, queue_factory, session_factory, monkeypatch):
    _, _, task_id = queued
    cancelled = asyncio.Event()
    async def slow(*args):
        try:
            await asyncio.sleep(30)
            return {'must_not_be_saved': True}
        finally:
            cancelled.set()
    queue = queue_factory()
    async def lost(claimed):
        return False
    monkeypatch.setattr(queue, 'heartbeat', lost)
    claim = await queue.claim(('file.inspect',))
    worker = Worker(queue, {'file.inspect': slow})
    worker.heartbeat_interval = 0.05
    await asyncio.wait_for(worker.execute(claim), 3)
    assert cancelled.is_set()
    record = await state(session_factory, task_id)
    assert record.status == 'processing' and record.result is None


@requires_worker
async def test_deleted_file_fails_without_leaking_paths(queued, client, session_factory, queue_factory):
    owner, file, task_id = queued
    async with session_factory() as db:
        await db.delete(await db.get(File, file.id))
        await db.commit()
    queue = queue_factory()
    await Worker(queue).execute(await queue.claim(('file.inspect',)))
    result = await client.get(f'/api/jobs/{task_id}', headers=owner.headers)
    assert result.status_code == 200 and result.json()['status'] == 'failed'
    assert result.json()['error_code'] == 'file_missing' and result.json()['file_id'] is None
    assert (await client.post(f'/api/jobs/{task_id}/retry', headers=owner.headers)).status_code == 404

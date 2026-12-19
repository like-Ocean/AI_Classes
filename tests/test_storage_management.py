import asyncio
from datetime import timedelta
import errno
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, update

from core.config import settings
from helpers.storage.lock_helper import storage_guard
from helpers.uploads import storage_helper as uploads
from models import (CourseTheme, File, HomeworkAssignment, HomeworkSubmission, HomeworkSubmissionFile,
                    Job, MaterialFile, PresentationArtifact, UploadSession)
from service.file_service import delete_file
from tests.test_resumable_uploads import TUS, metadata, patch, start
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.helpers.storage import upload_helper as cleanup_uploads
    from worker.handlers.storage_cleanup import cleanup_storage
    from worker.queue import PostgresQueue
    from worker.runtime import Worker
    from worker.storage import enqueue_cleanup


def age(path):
    os.utime(path, (1, 1), follow_symlinks=False)
    return path


async def quota(client, owner):
    response = await client.get('/api/files/storage', headers=owner.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def multipart(client, owner, data=b'12345'):
    return await client.post('/api/teacher/files/upload', headers=owner.headers,
                             files={'file': ('source.txt', data, 'text/plain')})


async def expire(session_factory, url):
    session_id = UUID(url.rsplit('/', 1)[1])
    async with session_factory() as db:
        await db.execute(update(UploadSession).where(UploadSession.id == session_id).values(
            expires_at=func.clock_timestamp() - timedelta(seconds=1)))
        await db.commit()
    return session_id


async def test_quota_reserves_whole_file_and_is_private(client, create_user, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_USER_QUOTA_BYTES', 10)
    owner, stranger = await create_user('teacher'), await create_user('student')
    url = await start(client, owner)
    await patch(client, owner, url, b'abcd')
    assert await quota(client, owner) == {'limit_bytes': 10, 'used_bytes': 0, 'reserved_bytes': 8,
                                        'available_bytes': 2, 'over_quota': False}
    assert (await quota(client, stranger))['reserved_bytes'] == 0
    assert (await client.get('/api/files/storage')).status_code == 401
    denied = await multipart(client, owner)
    assert denied.status_code == 413 and denied.json()['detail']['code'] == 'storage_quota_exceeded'


@pytest.mark.parametrize('other_upload', ['tus', 'multipart'])
async def test_concurrent_admission_cannot_exceed_quota(other_upload, client, create_user, session_factory, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_USER_QUOTA_BYTES', 8)
    owner = await create_user('teacher')
    async def tus_create():
        return await client.post('/api/uploads', headers={**owner.headers, **TUS,
            'Upload-Length': '5', 'Upload-Metadata': metadata(b'12345')})
    replies = await asyncio.gather(tus_create(), tus_create() if other_upload == 'tus' else multipart(client, owner))
    assert sorted(reply.status_code for reply in replies) == [201, 413]
    usage = await quota(client, owner)
    assert usage['used_bytes'] + usage['reserved_bytes'] == 5
    async with session_factory() as db:
        count = await db.scalar(select(func.count()).select_from(UploadSession))
        assert count in (0, 1)


async def test_completion_converts_reservation_and_dedup_is_counted_once(client, create_user, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_USER_QUOTA_BYTES', 10)
    owner = await create_user('teacher')
    first, second = await start(client, owner, b'12345'), await start(client, owner, b'12345')
    assert (await quota(client, owner))['reserved_bytes'] == 10
    ids = []
    for url in (first, second):
        assert (await patch(client, owner, url, b'12345')).status_code == 204
        response = await client.post(url + '/complete', headers=owner.headers)
        assert response.status_code == 200, response.text
        ids.append(response.json()['id'])
    assert ids[0] == ids[1]
    assert (await quota(client, owner))['used_bytes'] == 5
    assert (await quota(client, owner))['reserved_bytes'] == 0
    monkeypatch.setattr(settings, 'STORAGE_USER_QUOTA_BYTES', 5)
    assert (await multipart(client, owner)).json()['id'] == ids[0]
    denied = await multipart(client, owner, b'other')
    assert denied.status_code == 413


async def test_existing_files_above_lowered_limit_are_retained(client, create_user, monkeypatch):
    owner = await create_user('teacher')
    file = (await multipart(client, owner)).json()
    monkeypatch.setattr(settings, 'STORAGE_USER_QUOTA_BYTES', 4)
    usage = await quota(client, owner)
    assert usage['over_quota'] and usage['available_bytes'] == 0
    assert (await client.get(file['file_url'], headers=owner.headers)).content == b'12345'
    assert (await multipart(client, owner, b'x')).status_code == 413
    assert (await multipart(client, owner)).json()['id'] == file['id']


@requires_worker
async def test_expired_half_upload_releases_quota_after_cleanup(client, create_user, session_factory):
    owner = await create_user('teacher')
    url = await start(client, owner)
    await patch(client, owner, url, b'abcd')
    session_id = await expire(session_factory, url)
    directory = uploads.session_directory(session_id, settings)
    assert (await quota(client, owner))['reserved_bytes'] == 8
    result = await cleanup_storage({}, session_factory, settings)
    assert result['cleaned_sessions'] == 1 and result['reclaimed_bytes'] == 4
    assert not (directory / 'data.part').exists() and (directory / 'lock').exists()
    assert (await quota(client, owner))['reserved_bytes'] == 0
    head = await client.head(url, headers={**owner.headers, **TUS})
    assert head.status_code == 410
    assert (await cleanup_storage({}, session_factory, settings))['cleaned_sessions'] == 0
    async with session_factory() as db:
        session = await db.get(UploadSession, session_id)
        assert session.status == 'expired' and session.cleaned_at is not None


@requires_worker
async def test_cleanup_skips_busy_session(client, create_user, session_factory):
    owner = await create_user('teacher')
    url = await start(client, owner)
    await patch(client, owner, url, b'abcd')
    session_id = await expire(session_factory, url)
    async with uploads.upload_lock(session_id, settings) as directory:
        result = await cleanup_storage({}, session_factory, settings)
        assert result['busy_sessions'] == 1 and (directory / 'data.part').read_bytes() == b'abcd'
        assert (await quota(client, owner))['reserved_bytes'] == 8
    assert (await cleanup_storage({}, session_factory, settings))['cleaned_sessions'] == 1


@requires_worker
async def test_cleanup_failure_preserves_reservation_then_retry_recovers(client, create_user, session_factory, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner)
    await expire(session_factory, url)
    original = cleanup_uploads.discard
    def broken(*args):
        raise OSError(errno.EIO, 'simulated disk failure')
    monkeypatch.setattr(cleanup_uploads, 'discard', broken)
    result = await cleanup_storage({}, session_factory, settings)
    assert result['errors'] == 1
    assert (await quota(client, owner))['reserved_bytes'] == 8
    monkeypatch.setattr(cleanup_uploads, 'discard', original)
    assert (await cleanup_storage({}, session_factory, settings))['cleaned_sessions'] == 1
    assert (await quota(client, owner))['reserved_bytes'] == 0


@requires_worker
async def test_cancelled_upload_keeps_reservation_until_disk_removal(client, create_user, session_factory, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner)
    original = uploads.discard
    def broken(*args):
        raise OSError(errno.ENOSPC, 'simulated full disk')
    monkeypatch.setattr(uploads, 'discard', broken)
    assert (await client.delete(url, headers={**owner.headers, **TUS})).status_code == 507
    assert (await quota(client, owner))['reserved_bytes'] == 8
    monkeypatch.setattr(uploads, 'discard', original)
    assert (await cleanup_storage({}, session_factory, settings))['cleaned_sessions'] == 1
    assert (await quota(client, owner))['reserved_bytes'] == 0


async def test_failed_checksum_holds_quota_until_cancel(client, create_user, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_USER_QUOTA_BYTES', 8)
    owner = await create_user('teacher')
    url = await start(client, owner)
    await patch(client, owner, url, b'wrongsha')
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 422
    assert (await quota(client, owner))['reserved_bytes'] == 8
    assert (await multipart(client, owner, b'x')).status_code == 413
    assert (await client.delete(url, headers={**owner.headers, **TUS})).status_code == 204
    assert (await quota(client, owner))['reserved_bytes'] == 0


@requires_worker
async def test_orphan_cleanup_keeps_registered_active_recent_and_external_files(client, create_user, session_factory, tmp_path):
    owner = await create_user('teacher')
    file = (await multipart(client, owner)).json()
    async with session_factory() as db:
        registered = age(Path((await db.get(File, file['id'])).file_path))
    root = Path(settings.UPLOAD_DIR)
    orphan = root / 'orphan.txt'; orphan.write_bytes(b'garbage'); age(orphan)
    recent = root / 'recent.txt'; recent.write_bytes(b'recent')
    external = tmp_path / 'external.txt'; external.write_bytes(b'private'); age(external)
    (root / 'external-link.txt').symlink_to(external)
    url = await start(client, owner)
    session_id = UUID(url.rsplit('/', 1)[1])
    async with session_factory() as db:
        target = uploads.final_path(await db.get(UploadSession, session_id), settings)
    target.write_bytes(b'uncommitted candidate'); age(target)
    result = await cleanup_storage({}, session_factory, settings)
    assert result['orphan_files'] == 1 and not orphan.exists()
    assert all(path.exists() for path in (registered, recent, external, target))
    assert (await client.get(file['file_url'], headers=owner.headers)).content == b'12345'
    assert (await quota(client, owner))['reserved_bytes'] == 8


@requires_worker
async def test_orphan_staging_is_cleaned_without_removing_lock_or_active_session(client, create_user, session_factory):
    owner = await create_user('teacher')
    url = await start(client, owner)
    active_id = UUID(url.rsplit('/', 1)[1])
    active_dir = uploads.session_directory(active_id, settings)
    age(active_dir / 'data.part'); age(active_dir)
    orphan = uploads.session_directory(uuid4(), settings)
    orphan.mkdir()
    part = orphan / 'data.part'; part.write_bytes(b'partial'); age(part); age(orphan)
    result = await cleanup_storage({}, session_factory, settings)
    assert result['orphan_files'] == 1 and not part.exists() and (orphan / 'lock').exists()
    assert (active_dir / 'data.part').exists()


@requires_worker
async def test_cleanup_does_not_race_uncommitted_source_write(session_factory):
    root = Path(settings.UPLOAD_DIR)
    orphan = root / 'pending.txt'; orphan.write_bytes(b'pending'); age(orphan)
    async with storage_guard(root):
        result = await cleanup_storage({}, session_factory, settings)
        assert result['source_busy'] and orphan.exists()
    assert (await cleanup_storage({}, session_factory, settings))['orphan_files'] == 1
    assert not orphan.exists()


@requires_worker
async def test_processed_cleanup_preserves_artifacts_checkpoints_and_model_cache(client, create_user, session_factory):
    owner = await create_user('teacher')
    file = (await multipart(client, owner)).json()
    root = Path(settings.PROCESSED_DIR)
    for name in ('artifacts', 'summary-progress', 'cache'):
        (root / name).mkdir(parents=True, exist_ok=True)
    artifact_id, job_id = uuid4(), uuid4()
    relative = f'artifacts/{artifact_id.hex}.pdf'
    pdf = root / relative; pdf.write_bytes(b'pdf'); age(pdf)
    orphan = root / 'artifacts/orphan.pdf'; orphan.write_bytes(b'orphan'); age(orphan)
    cached = root / 'artifacts/cached.pdf'; cached.write_bytes(b'cached'); age(cached)
    key = 'lecture.summary:test-profile:source'
    name = hashlib.sha256(key.encode()).hexdigest() + '.json'
    checkpoint = root / 'summary-progress' / name; checkpoint.write_text('{"requests": 12}'); age(checkpoint)
    manifest = root / 'cache' / name; manifest.write_text(json.dumps({'relative_path': 'artifacts/cached.pdf'})); age(manifest)
    models = Path(settings.TRANSCRIPTION_MODEL_DIR); models.mkdir(); model = models / 'model.bin'; model.write_bytes(b'model'); age(model)
    async with session_factory() as db:
        db.add(Job(id=job_id, type='lecture.summary', payload={}, idempotency_key=key, file_id=file['id']))
        await db.flush()
        db.add(PresentationArtifact(id=artifact_id, source_file_id=file['id'], job_id=job_id,
            source_hash='a'*64, source_size=5, converter_version='test', relative_path=relative,
            sha256='b'*64, size_bytes=3, page_count=1))
        await db.commit()
    result = await cleanup_storage({}, session_factory, settings)
    assert result['orphan_files'] == 1 and not orphan.exists()
    assert all(path.exists() for path in (pdf, cached, checkpoint, manifest, model))


@requires_worker
async def test_media_guard_survives_until_queue_finish(client, create_user, session_factory, monkeypatch):
    owner = await create_user('teacher')
    file = (await multipart(client, owner)).json()
    async with session_factory() as db:
        db.add(Job(id=uuid4(), type='presentation.pdf', payload={}, idempotency_key='guard:test', file_id=file['id']))
        await db.commit()
    queue = PostgresQueue(session_factory, 'guard-worker')
    original = queue.finish
    observed = []
    async def handler(*args):
        result = await cleanup_storage({}, session_factory, settings)
        observed.append(result['processing_busy'])
        return {'ok': True}
    async def finish(claimed, result):
        async with storage_guard(settings.PROCESSED_DIR, shared=False, wait=False) as acquired:
            observed.append(not acquired)
        return await original(claimed, result)
    monkeypatch.setattr(queue, 'finish', finish)
    claimed = await queue.claim(('presentation.pdf',))
    await Worker(queue, {'presentation.pdf': handler}).execute(claimed)
    assert observed == [True, True]
    async with session_factory() as db:
        assert (await db.get(Job, claimed.id)).status == 'done'


@requires_worker
async def test_cleanup_batch_limit(session_factory, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_CLEANUP_BATCH_SIZE', 2)
    root = Path(settings.UPLOAD_DIR)
    for i in range(5):
        path = root / f'orphan-{i}.txt'; path.write_bytes(b'x'); age(path)
    results = [await cleanup_storage({}, session_factory, settings) for _ in range(3)]
    assert [result['orphan_files'] for result in results] == [2, 2, 1]
    assert not list(root.glob('orphan-*'))


@requires_worker
async def test_scheduling_is_shared_and_cleanup_runs_through_queue(session_factory):
    await asyncio.gather(*(enqueue_cleanup(session_factory, settings) for _ in range(5)))
    async with session_factory() as db:
        jobs = (await db.scalars(select(Job))).all()
        assert len(jobs) == 1 and jobs[0].type == 'storage.cleanup'
    queue = PostgresQueue(session_factory, 'cleanup-worker')
    claimed = await queue.claim(('storage.cleanup',))
    await Worker(queue).execute(claimed)
    await enqueue_cleanup(session_factory, settings)
    async with session_factory() as db:
        job = await db.get(Job, claimed.id)
        assert job.status == 'done' and job.result['errors'] == 0
        assert await db.scalar(select(func.count()).select_from(Job)) == 1


@requires_worker
async def test_scheduler_disabled(session_factory, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_CLEANUP_ENABLED', False)
    await enqueue_cleanup(session_factory, settings)
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 0


@pytest.mark.parametrize('reference', ['material', 'logo', 'homework', 'job'])
async def test_explicit_delete_protects_used_files(reference, client, create_user, create_course_with_material, session_factory):
    owner = await create_user('teacher')
    course = await create_course_with_material(owner)
    file = (await multipart(client, owner)).json()
    async with session_factory() as db:
        if reference == 'material':
            db.add(MaterialFile(material_id=course.material_id, file_id=file['id']))
        elif reference == 'logo':
            db.add(CourseTheme(course_id=course.course_id, palette={}, logo_file_id=file['id']))
        elif reference == 'job':
            db.add(Job(id=uuid4(), type='file.inspect', payload={}, idempotency_key='active:test', file_id=file['id']))
        else:
            assignment = HomeworkAssignment(course_id=course.course_id, module_id=course.module_id,
                material_id=course.material_id, description='test', allowed_formats=['txt'],
                deadline=await db.scalar(select(func.clock_timestamp())))
            db.add(assignment); await db.flush()
            submission = HomeworkSubmission(assignment_id=assignment.id, student_id=owner.id)
            db.add(submission); await db.flush()
            db.add(HomeworkSubmissionFile(submission_id=submission.id, file_id=file['id']))
        await db.commit()
        with pytest.raises(HTTPException) as error:
            await delete_file(file['id'], db)
        assert error.value.status_code == 400
    assert (await client.get(file['file_url'], headers=owner.headers)).content == b'12345'


async def test_explicit_delete_releases_used_space(client, create_user, session_factory):
    owner = await create_user('teacher')
    file = (await multipart(client, owner)).json()
    async with session_factory() as db:
        await delete_file(file['id'], db)
    assert (await quota(client, owner))['used_bytes'] == 0


@pytest.mark.parametrize('committed', [False, True])
@requires_worker
async def test_cleanup_recovers_after_uncertain_db_commit(committed, client, create_user, session_factory, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.ext.asyncio import AsyncSession
    owner = await create_user('teacher')
    url = await start(client, owner)
    await patch(client, owner, url, b'abcd')
    session_id = await expire(session_factory, url)
    original, failed = AsyncSession.commit, []
    async def lose_ack(db):
        cleaning = any(isinstance(row, UploadSession) and row.cleaned_at is not None for row in db.dirty)
        if cleaning and not failed:
            failed.append(True)
            if committed:
                await original(db)
            raise SQLAlchemyError('simulated missing cleanup acknowledgement')
        await original(db)
    monkeypatch.setattr(AsyncSession, 'commit', lose_ack)
    with pytest.raises(SQLAlchemyError):
        await cleanup_storage({}, session_factory, settings)
    monkeypatch.setattr(AsyncSession, 'commit', original)
    assert not (uploads.session_directory(session_id, settings) / 'data.part').exists()
    assert (await quota(client, owner))['reserved_bytes'] == (0 if committed else 8)
    await cleanup_storage({}, session_factory, settings)
    assert (await quota(client, owner))['reserved_bytes'] == 0


@requires_worker
async def test_worker_schedules_cleanup_without_api_requests(session_factory):
    queue = PostgresQueue(session_factory, 'scheduled-cleanup-worker', settings.model_copy(update={'WORKER_POLL_SECONDS': 0.1}))
    stop = asyncio.Event()
    running = asyncio.create_task(Worker(queue).run(stop))
    try:
        async with asyncio.timeout(5):
            while True:
                async with session_factory() as db:
                    job = await db.scalar(select(Job).where(Job.type == 'storage.cleanup', Job.status == 'done'))
                    if job is not None:
                        assert job.result['errors'] == 0
                        break
                await asyncio.sleep(0.05)
    finally:
        stop.set()
        await asyncio.wait_for(running, 5)


async def test_quota_rejects_multipart_when_disk_reserve_is_unavailable(client, create_user, monkeypatch):
    owner = await create_user('teacher')
    monkeypatch.setattr(settings, 'UPLOAD_MIN_FREE_BYTES', 2 ** 62)
    response = await multipart(client, owner)
    assert response.status_code == 507
    assert (await quota(client, owner))['used_bytes'] == 0


@pytest.mark.parametrize('configuration', ['application', 'overlap', 'same'])
@requires_worker
async def test_cleanup_rejects_unsafe_storage_roots(configuration, session_factory):
    from helpers.jobs.job_helper import TaskError
    changes = ({'UPLOAD_DIR': '.'} if configuration == 'application' else
               {'PROCESSED_DIR': settings.UPLOAD_DIR + '/processed'} if configuration == 'overlap' else
               {'PROCESSED_DIR': settings.UPLOAD_DIR})
    with pytest.raises(TaskError) as error:
        await cleanup_storage({}, session_factory, settings.model_copy(update=changes))
    assert error.value.code == 'storage_configuration' and error.value.permanent


@requires_worker
async def test_disabled_cleanup_keeps_existing_orphans(session_factory, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_CLEANUP_ENABLED', False)
    path = Path(settings.UPLOAD_DIR) / 'orphan.txt'; path.write_bytes(b'data'); age(path)
    assert await cleanup_storage({}, session_factory, settings) == {'disabled': True}
    assert path.read_bytes() == b'data'


@requires_worker
async def test_staging_orphan_batches_continue_without_new_grace_period(session_factory, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_CLEANUP_BATCH_SIZE', 2)
    directory = uploads.session_directory(uuid4(), settings)
    directory.mkdir(parents=True)
    for i in range(5):
        path = directory / f'.patch-{i}'; path.write_bytes(b'x'); age(path)
    results = [await cleanup_storage({}, session_factory, settings) for _ in range(3)]
    assert [result['orphan_files'] for result in results] == [2, 2, 1]
    assert list(directory.iterdir()) == [directory / 'lock']


@requires_worker
async def test_failed_directory_sync_does_not_release_reservation(client, create_user, session_factory, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner)
    await patch(client, owner, url, b'abcd')
    original = uploads.sync_directory
    def broken(*args):
        raise OSError(errno.EIO, 'simulated unlink fsync failure')
    monkeypatch.setattr(uploads, 'sync_directory', broken)
    assert (await client.delete(url, headers={**owner.headers, **TUS})).status_code == 503
    assert (await quota(client, owner))['reserved_bytes'] == 8
    monkeypatch.setattr(uploads, 'sync_directory', original)
    await cleanup_storage({}, session_factory, settings)
    assert (await quota(client, owner))['reserved_bytes'] == 0

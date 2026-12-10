from datetime import timedelta
import hashlib
import json
import logging
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select

from helpers.jobs.job_helper import TaskError
from helpers.jobs.thread_helper import run_blocking
from helpers.storage.cleanup_helper import old_files, remove_old_files, staging_directories, validate_storage_roots
from helpers.storage.lock_helper import storage_guard
from helpers.uploads import storage_helper as uploads
from models import File, Job, LectureSummaryArtifact, PresentationArtifact, TranscriptionArtifact, UploadSession

logger = logging.getLogger(__name__)
PROCESSED_DIRECTORIES = ('artifacts', 'cache', 'transcriptions', 'transcription-cache',
                         'summaries', 'summary-cache', 'summary-progress')


async def clean_sessions(session_factory, config, result):
    async with session_factory() as db:
        now = await db.scalar(select(func.clock_timestamp()))
        ids = (await db.scalars(select(UploadSession.id).where(
            UploadSession.cleaned_at.is_(None), or_(UploadSession.status.in_(('completed', 'cancelled', 'expired')),
                                                   UploadSession.expires_at <= now))
            .order_by(UploadSession.expires_at, UploadSession.id).limit(config.STORAGE_CLEANUP_BATCH_SIZE))).all()
    for session_id in ids:
        try:
            if uploads.session_directory(session_id, config).is_symlink():
                result['errors'] += 1
                continue
            async with uploads.upload_lock(session_id, config, wait=False) as directory:
                if directory is None:
                    result['busy_sessions'] += 1
                    continue
                async with storage_guard(config.UPLOAD_DIR):
                    async with session_factory() as db:
                        session = await db.scalar(select(UploadSession).where(
                            UploadSession.id == session_id).with_for_update())
                        now = await db.scalar(select(func.clock_timestamp()))
                        if session is None or session.cleaned_at is not None:
                            continue
                        if session.status in ('uploading', 'uploaded', 'failed'):
                            if session.expires_at > now:
                                continue
                            session.status, session.error_code = 'expired', 'upload_expired'
                        target = uploads.final_path(session, config)
                        paths = (await db.scalars(select(File.file_path))).all()
                        kept = target if any(Path(path).resolve() == target for path in paths) else None
                        _, reclaimed = await run_blocking(uploads.discard, directory, session, config, kept)
                        session.cleaned_at, session.updated_at = now, now
                        await db.commit()
                        result['cleaned_sessions'] += 1
                        result['reclaimed_bytes'] += reclaimed
        except (OSError, HTTPException, uploads.UploadStorageError) as error:
            result['errors'] += 1
            logger.warning('Upload cleanup failed (%s)', type(error).__name__)


async def clean_staging_orphans(session_factory, config, cutoff, result):
    directories = await run_blocking(staging_directories, config.UPLOAD_STAGING_DIR, cutoff,
                                     config.STORAGE_CLEANUP_BATCH_SIZE)
    remaining = config.STORAGE_CLEANUP_BATCH_SIZE
    for directory in directories:
        try:
            session_id = UUID(directory.name)
            if str(session_id) != directory.name:
                continue
            async with uploads.upload_lock(session_id, config, wait=False) as locked:
                if locked is None:
                    continue
                async with session_factory() as db:
                    if await db.get(UploadSession, session_id) is not None:
                        continue
                paths = await run_blocking(old_files, directory, ('',), set(), cutoff, remaining)
                count, size = await run_blocking(remove_old_files, paths, cutoff)
                result['orphan_files'] += count
                result['reclaimed_bytes'] += size
                remaining -= count
                if remaining <= 0:
                    break
        except (ValueError, OSError, HTTPException) as error:
            result['errors'] += 1
            logger.warning('Orphan staging cleanup failed (%s)', type(error).__name__)


async def clean_source_orphans(session_factory, config, cutoff, result):
    async with storage_guard(config.UPLOAD_DIR, shared=False, wait=False) as acquired:
        if not acquired:
            result['source_busy'] = True
            return
        root = Path(config.UPLOAD_DIR).resolve()
        async with session_factory() as db:
            paths = (await db.scalars(select(File.file_path))).all()
            protected = {Path(path).resolve() for path in paths}
            targets = (await db.scalars(select(UploadSession.target_filename).where(
                UploadSession.status != 'completed', UploadSession.cleaned_at.is_(None)))).all()
            protected.update(root / name for name in targets)
        paths = await run_blocking(old_files, root, ('',), protected, cutoff, config.STORAGE_CLEANUP_BATCH_SIZE)
        count, size = await run_blocking(remove_old_files, paths, cutoff)
        result['orphan_files'] += count
        result['reclaimed_bytes'] += size


def protect_caches(root, keys, protected, max_bytes):
    for key in keys:
        name = hashlib.sha256(key.encode()).hexdigest() + '.json'
        for directory in ('cache', 'transcription-cache', 'summary-cache', 'summary-progress'):
            manifest = root / directory / name
            protected.add(manifest)
            try:
                if manifest.is_symlink() or manifest.stat().st_size > max_bytes:
                    continue
                data = json.loads(manifest.read_bytes())
                relative = data.get('relative_path') if isinstance(data, dict) else None
                if isinstance(relative, str):
                    path = (root / relative).resolve()
                    if path.is_relative_to(root):
                        protected.add(path)
            except (OSError, ValueError):
                pass
    return protected


async def clean_processed_orphans(session_factory, config, cutoff, result):
    async with storage_guard(config.PROCESSED_DIR, shared=False, wait=False) as acquired:
        if not acquired:
            result['processing_busy'] = True
            return
        root = Path(config.PROCESSED_DIR).resolve()
        async with session_factory() as db:
            protected = set()
            for model in (PresentationArtifact, TranscriptionArtifact, LectureSummaryArtifact):
                paths = (await db.scalars(select(model.relative_path))).all()
                protected.update((root / path).resolve() for path in paths)
            keys = (await db.scalars(select(Job.idempotency_key).join(File, File.id == Job.file_id)
                .where(Job.type.in_(('presentation.pdf', 'audio.transcribe', 'lecture.summary'))))).all()
        protected = await run_blocking(protect_caches, root, keys, protected,
            max(config.TRANSCRIPTION_MAX_OUTPUT_BYTES, config.SUMMARY_MAX_OUTPUT_BYTES) + 65536)
        paths = await run_blocking(old_files, root, PROCESSED_DIRECTORIES, protected, cutoff,
                                   config.STORAGE_CLEANUP_BATCH_SIZE)
        count, size = await run_blocking(remove_old_files, paths, cutoff)
        result['orphan_files'] += count
        result['reclaimed_bytes'] += size


async def cleanup_storage(data, session_factory, config):
    if data != {}:
        raise TaskError('invalid_payload', permanent=True)
    if not config.STORAGE_CLEANUP_ENABLED:
        return {'disabled': True}
    try:
        validate_storage_roots(config)
    except ValueError:
        raise TaskError('storage_configuration', permanent=True) from None
    result = {'cleaned_sessions': 0, 'orphan_files': 0, 'reclaimed_bytes': 0,
              'busy_sessions': 0, 'source_busy': False, 'processing_busy': False, 'errors': 0}
    async with session_factory() as db:
        now = await db.scalar(select(func.clock_timestamp()))
    cutoff = (now - timedelta(seconds=config.STORAGE_ORPHAN_GRACE_SECONDS)).timestamp()
    await clean_sessions(session_factory, config, result)
    await clean_staging_orphans(session_factory, config, cutoff, result)
    await clean_source_orphans(session_factory, config, cutoff, result)
    await clean_processed_orphans(session_factory, config, cutoff, result)
    return result

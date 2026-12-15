import asyncio
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from core.config import settings
from helpers.jobs.thread_helper import run_blocking
from helpers.storage.lock_helper import storage_guard
from helpers.storage.quota_helper import require_capacity
from helpers.uploads import storage_helper as storage
from helpers.uploads.tus_helper import parse_checksum, parse_metadata, nonnegative_integer
from models import File, Role, UploadSession, User
from models.common import RoleType


async def _load(session_id, user, db, *, lock=False):
    statement = select(UploadSession).where(UploadSession.id == session_id).execution_options(populate_existing=True)
    if lock:
        statement = statement.with_for_update()
    session = await db.scalar(statement)
    if session is None:
        raise HTTPException(404, 'Upload session not found')
    if session.created_by != user.id:
        role = await db.scalar(select(Role.name).where(Role.id == user.active_role_id))
        if role != RoleType.admin:
            raise HTTPException(403, 'You do not have access to this upload')
    return session


async def _expire(session, db):
    now = await db.scalar(select(func.clock_timestamp()))
    if session.status in ('uploading', 'uploaded') and session.expires_at <= now:
        session.status, session.error_code, session.updated_at = 'expired', 'upload_expired', now
        await db.commit()


def _require_active(session):
    if session.status in ('expired', 'cancelled'):
        raise HTTPException(410, 'Upload session is no longer available')
    if session.status == 'failed':
        raise HTTPException(409, 'Upload data is invalid; cancel this session and start a new one')


async def _fail_storage(session, db, error):
    session.status, session.error_code = 'failed', error.code
    session.updated_at = await db.scalar(select(func.clock_timestamp()))
    await db.commit()
    raise HTTPException(
        422 if error.code == 'checksum_mismatch' else 409,
        'Whole-file checksum mismatch' if error.code == 'checksum_mismatch' else 'Stored upload data is unavailable or invalid'
    )


async def create_upload(request, user, db):
    if request.headers.get('upload-defer-length') is not None:
        raise HTTPException(400, 'Deferred upload length is not supported')
    length = nonnegative_integer(request.headers.get('upload-length'), 'Upload-Length')
    if length > settings.MAX_FILE_SIZE:
        raise HTTPException(413, 'File exceeds the maximum permitted size')
    filename, mime, sha256, metadata = parse_metadata(request.headers.get('upload-metadata'), settings)
    if request.headers.get('content-length') not in (None, '0'):
        raise HTTPException(400, 'Upload creation must not contain file data')
    try:
        async with asyncio.timeout(settings.UPLOAD_CHUNK_TIMEOUT_SECONDS):
            async for data in request.stream():
                if data:
                    raise HTTPException(400, 'Upload creation must not contain file data')
    except TimeoutError:
        raise HTTPException(408, 'Upload creation timed out') from None
    except ClientDisconnect:
        raise HTTPException(400, 'Upload creation was interrupted') from None
    await db.scalar(select(User).where(User.id == user.id).with_for_update(key_share=True))
    now = await db.scalar(select(func.clock_timestamp()))
    active = await db.scalar(select(func.count()).select_from(UploadSession).where(
        UploadSession.created_by == user.id, UploadSession.status.in_(('uploading', 'uploaded', 'failed')),
        UploadSession.expires_at > now))
    if active >= settings.UPLOAD_MAX_ACTIVE_SESSIONS:
        raise HTTPException(429, 'Too many unfinished uploads')
    await require_capacity(user.id, length, db, settings)
    session_id = uuid4()
    session = UploadSession(id=session_id, created_by=user.id, original_filename=filename, mime_type=mime,
        target_filename=f'resumable-{session_id.hex}{Path(filename).suffix}', expected_sha256=sha256,
        upload_metadata=metadata, total_bytes=length, uploaded_bytes=0,
        status='uploaded' if length == 0 else 'uploading', expires_at=now + timedelta(seconds=settings.UPLOAD_SESSION_TTL_SECONDS))
    try:
        async with storage.upload_lock(session_id, settings):
            await run_blocking(storage.ensure_space, Path(settings.UPLOAD_STAGING_DIR).resolve(), settings)
            await run_blocking(storage.initialize, session_id, settings)
            db.add(session)
            await db.commit()
            return session
    except OSError as error:
        await db.rollback()
        raise storage.storage_http_error(error) from None
    except SQLAlchemyError:
        await db.rollback()
        raise HTTPException(503, 'Upload metadata is temporarily unavailable; retry the request') from None


async def inspect_upload(session_id, user, db, *, allow_terminal=False):
    await _load(session_id, user, db)
    await db.commit()
    async with storage.upload_lock(session_id, settings) as directory:
        session = await _load(session_id, user, db, lock=True)
        await _expire(session, db)
        if not allow_terminal:
            _require_active(session)
        if session.status in ('uploading', 'uploaded'):
            try:
                await run_blocking(storage.reconcile, directory, session.uploaded_bytes)
            except storage.UploadStorageError as error:
                await _fail_storage(session, db, error)
        file = await db.get(File, session.file_id) if session.file_id else None
        await db.commit()
        return session, file


async def append_upload(session_id, request, user, db):
    offset = nonnegative_integer(request.headers.get('upload-offset'), 'Upload-Offset')
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/offset+octet-stream':
        raise HTTPException(415, 'PATCH requires application/offset+octet-stream')
    checksum = parse_checksum(request.headers.get('upload-checksum'))
    await _load(session_id, user, db)
    await db.commit()
    async with storage.upload_lock(session_id, settings) as directory:
        session = await _load(session_id, user, db, lock=True)
        await _expire(session, db)
        _require_active(session)
        if session.uploaded_bytes != offset:
            raise HTTPException(409, 'Upload offset does not match', headers={'Upload-Offset': str(session.uploaded_bytes)})
        if session.status == 'completed':
            raise HTTPException(409, 'Upload is already registered', headers={'Upload-Offset': str(session.uploaded_bytes)})
        try:
            await run_blocking(storage.reconcile, directory, offset)
        except storage.UploadStorageError as error:
            await _fail_storage(session, db, error)
        await db.commit()
        chunk = None
        try:
            await run_blocking(storage.ensure_space, directory, settings, settings.UPLOAD_MAX_CHUNK_SIZE)
            chunk, size = await storage.receive_chunk(request, directory, session.total_bytes - offset, checksum, settings)
            await run_blocking(storage.append_chunk, directory, chunk, offset)
            session = await _load(session_id, user, db, lock=True)
            await _expire(session, db)
            _require_active(session)
            session.uploaded_bytes = offset + size
            session.status = 'uploaded' if session.uploaded_bytes == session.total_bytes else 'uploading'
            session.updated_at = await db.scalar(select(func.clock_timestamp()))
            await db.commit()
            return session
        except OSError as error:
            await db.rollback()
            raise storage.storage_http_error(error) from None
        except SQLAlchemyError:
            await db.rollback()
            raise HTTPException(503, 'Upload offset could not be confirmed; check HEAD before retrying') from None
        except ClientDisconnect:
            raise HTTPException(400, 'Upload chunk was interrupted; check HEAD before retrying') from None
        except TimeoutError:
            raise HTTPException(408, 'Upload chunk timed out; check HEAD before retrying') from None
        finally:
            if chunk is not None:
                chunk.unlink(missing_ok=True)


async def complete_upload(session_id, user, db):
    await _load(session_id, user, db)
    await db.commit()
    async with storage.upload_lock(session_id, settings) as directory:
        session = await _load(session_id, user, db, lock=True)
        await _expire(session, db)
        _require_active(session)
        if session.status == 'completed':
            file = await db.get(File, session.file_id) if session.file_id else None
            if file is None:
                raise HTTPException(410, 'Registered file was deleted')
            await db.commit()
            await run_blocking(storage.discard, directory, session, settings, file.file_path)
            session.cleaned_at = await db.scalar(select(func.clock_timestamp()))
            await db.commit()
            return file
        if session.status != 'uploaded' or session.uploaded_bytes != session.total_bytes:
            raise HTTPException(409, 'Upload has not received all its bytes')
        await db.commit()
        async with storage_guard(settings.UPLOAD_DIR):
            return await _complete_locked(session_id, user, db, directory, session)


async def _complete_locked(session_id, user, db, directory, session):
    try:
        await run_blocking(storage.ensure_space, Path(settings.UPLOAD_DIR).resolve(), settings, session.total_bytes)
        await run_blocking(storage.materialize, session, directory, settings)
        await db.scalar(select(User).where(User.id == session.created_by).with_for_update(key_share=True))
        session = await _load(session_id, user, db, lock=True)
        await _expire(session, db)
        _require_active(session)
        candidates = (await db.scalars(select(File).where(
            File.uploaded_by == session.created_by, File.file_hash == session.expected_sha256,
            File.file_size == session.total_bytes).order_by(File.id).with_for_update())).all()
        file = None
        for candidate in candidates:
            path = Path(candidate.file_path).resolve()
            if path.is_relative_to(Path(settings.UPLOAD_DIR).resolve()) and await run_blocking(
                storage.matches_file, path, session.total_bytes, session.expected_sha256):
                file = candidate
                break
        if file is None:
            file = File(filename=session.target_filename, original_filename=session.original_filename,
                file_path=str(Path(settings.UPLOAD_DIR) / session.target_filename), file_url='',
                file_size=session.total_bytes, mime_type=session.mime_type,
                file_hash=session.expected_sha256, uploaded_by=session.created_by)
            db.add(file)
            await db.flush()
        file.file_url = f'/api/files/{file.id}/download'
        session.status, session.file_id, session.error_code = 'completed', file.id, None
        session.updated_at = await db.scalar(select(func.clock_timestamp()))
        await db.commit()
        await run_blocking(storage.discard, directory, session, settings, file.file_path)
        session.cleaned_at = await db.scalar(select(func.clock_timestamp()))
        await db.commit()
        return file
    except storage.UploadStorageError as error:
        session = await _load(session_id, user, db, lock=True)
        await _fail_storage(session, db, error)
    except OSError as error:
        await db.rollback()
        raise storage.storage_http_error(error) from None
    except SQLAlchemyError:
        await db.rollback()
        raise HTTPException(503, 'File registration could not be confirmed; retry completion') from None


async def cancel_upload(session_id, user, db):
    await _load(session_id, user, db)
    await db.commit()
    async with storage.upload_lock(session_id, settings) as directory:
        session = await _load(session_id, user, db, lock=True)
        if session.status == 'completed':
            raise HTTPException(409, 'Registered files must be managed separately from upload sessions')
        session.status, session.error_code = 'cancelled', 'upload_cancelled'
        session.updated_at = await db.scalar(select(func.clock_timestamp()))
        await db.commit()
        await run_blocking(storage.discard, directory, session, settings)
        session.cleaned_at = await db.scalar(select(func.clock_timestamp()))
        await db.commit()

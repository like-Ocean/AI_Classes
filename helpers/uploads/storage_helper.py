import asyncio
from contextlib import asynccontextmanager
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
from uuid import uuid4

from fastapi import HTTPException
from helpers.jobs.thread_helper import run_blocking


class UploadStorageError(Exception):
    def __init__(self, code):
        self.code = code


def session_directory(session_id, config):
    return Path(config.UPLOAD_STAGING_DIR).resolve() / str(session_id)


def final_path(session, config):
    root = Path(config.UPLOAD_DIR).resolve()
    path = root / session.target_filename
    if path.parent != root or Path(session.target_filename).name != session.target_filename:
        raise UploadStorageError('invalid_storage_path')
    return path


def sync_directory(directory):
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@asynccontextmanager
async def upload_lock(session_id, config, *, wait=True):
    directory = session_directory(session_id, config)
    descriptor = None
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(directory / 'lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            async with asyncio.timeout(config.UPLOAD_LOCK_TIMEOUT_SECONDS):
                while True:
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if not wait:
                            yield None
                            return
                        await asyncio.sleep(0.05)
        except TimeoutError:
            raise HTTPException(423, 'Upload is busy; retry after checking its offset') from None
        yield directory
    except OSError as error:
        raise storage_http_error(error) from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def initialize(session_id, config):
    directory = session_directory(session_id, config)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / 'data.part').open('xb') as output:
        output.flush()
        os.fsync(output.fileno())
    sync_directory(directory)
    sync_directory(directory.parent)


def reconcile(directory, offset):
    for chunk in directory.glob('.patch-*'):
        chunk.unlink(missing_ok=True)
    path = directory / 'data.part'
    if path.is_symlink():
        raise UploadStorageError('staging_corrupt')
    if not path.exists():
        if offset:
            raise UploadStorageError('staging_missing')
        with path.open('xb') as output:
            os.fsync(output.fileno())
        sync_directory(directory)
    if path.stat().st_size < offset:
        raise UploadStorageError('staging_corrupt')
    if path.stat().st_size > offset:
        with path.open('r+b') as output:
            output.truncate(offset)
            output.flush()
            os.fsync(output.fileno())


def append_chunk(directory, chunk, offset):
    path = directory / 'data.part'
    descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    with os.fdopen(descriptor, 'r+b') as output, chunk.open('rb') as source:
        output.seek(offset)
        output.truncate()
        shutil.copyfileobj(source, output, length=1024 * 1024)
        output.flush()
        os.fsync(output.fileno())


def matches_file(path, size, sha256):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
            return False
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            while data := stream.read(1024 * 1024):
                digest.update(data)
        return digest.hexdigest() == sha256
    except OSError:
        return False


def materialize(session, directory, config):
    target = final_path(session, config)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.parent / f'.upload-{session.id}.tmp'
    temporary.unlink(missing_ok=True)
    if target.exists():
        if not matches_file(target, session.total_bytes, session.expected_sha256):
            raise UploadStorageError('staging_corrupt')
        return target
    source = directory / 'data.part'
    if source.is_symlink() or not source.is_file():
        raise UploadStorageError('staging_missing')
    try:
        digest, size = hashlib.sha256(), 0
        with source.open('rb') as incoming, temporary.open('xb') as output:
            while data := incoming.read(1024 * 1024):
                size += len(data)
                if size > session.total_bytes:
                    raise UploadStorageError('checksum_mismatch')
                digest.update(data)
                output.write(data)
            if size != session.total_bytes or digest.hexdigest() != session.expected_sha256:
                raise UploadStorageError('checksum_mismatch')
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary, target)
        sync_directory(target.parent)
        return target
    finally:
        temporary.unlink(missing_ok=True)


def discard(directory, session, config, kept_path=None):
    target = final_path(session, config)
    paths = [directory / 'data.part', *directory.glob('.patch-*'),
             target.parent / f'.upload-{session.id}.tmp']
    if kept_path is None or target != Path(kept_path).resolve():
        paths.append(target)
    removed, size = 0, 0
    for path in paths:
        try:
            info = path.lstat()
            path.unlink()
            removed += 1
            size += info.st_size
        except FileNotFoundError:
            pass
    for parent in {directory, target.parent}:
        if parent.exists():
            sync_directory(parent)
    return removed, size


def ensure_space(path, config, required=0):
    path.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(path).free < config.UPLOAD_MIN_FREE_BYTES + required:
        raise HTTPException(507, 'Not enough disk space for this upload')


def storage_http_error(error):
    return HTTPException(
        507 if error.errno == errno.ENOSPC else 503,
        'Upload storage is full' if error.errno == errno.ENOSPC else 'Upload storage is temporarily unavailable'
    )


async def receive_chunk(request, directory, remaining, checksum, config):
    path = directory / f'.patch-{uuid4().hex}'
    expected_length = request.headers.get('content-length')
    from .tus_helper import nonnegative_integer
    if expected_length is not None:
        expected_length = nonnegative_integer(expected_length, 'Content-Length')
        if expected_length > min(remaining, config.UPLOAD_MAX_CHUNK_SIZE):
            raise HTTPException(413, 'Upload chunk exceeds the permitted size')
    digest = hashlib.new(checksum[0]) if checksum else None
    size = 0
    try:
        async with asyncio.timeout(config.UPLOAD_CHUNK_TIMEOUT_SECONDS):
            with path.open('xb') as output:
                async for data in request.stream():
                    size += len(data)
                    if size > min(remaining, config.UPLOAD_MAX_CHUNK_SIZE):
                        raise HTTPException(413, 'Upload chunk exceeds the permitted size')
                    if digest:
                        digest.update(data)
                    await run_blocking(output.write, data)
                if expected_length is not None and size != expected_length:
                    raise HTTPException(400, 'Content-Length does not match the received chunk')
                if checksum and digest.digest() != checksum[1]:
                    raise HTTPException(460, 'Upload chunk checksum mismatch')
                output.flush()
        return path, size
    except BaseException:
        path.unlink(missing_ok=True)
        raise

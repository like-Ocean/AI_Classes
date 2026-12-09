import asyncio
import hashlib
import threading
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError
from sqlalchemy import select

from helpers.jobs.job_helper import TaskError
from models import File


class FileInspectPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file_id: StrictInt = Field(gt=0)
    expected_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    expected_size: StrictInt = Field(ge=0)


def inspect_bytes(path, root, payload, cancelled):
    try:
        path = Path(path).resolve()
        if not path.is_relative_to(Path(root).resolve()):
            raise TaskError('invalid_file_path', permanent=True)
        digest = hashlib.sha256()
        size = 0
        with path.open('rb') as stream:
            while chunk := stream.read(1024 * 1024):
                if cancelled.is_set():
                    raise TaskError('worker_shutdown')
                digest.update(chunk)
                size += len(chunk)
        if digest.hexdigest() != payload.expected_hash or size != payload.expected_size:
            raise TaskError('file_integrity', permanent=True)
        return {'file_id': payload.file_id, 'size_bytes': size, 'sha256': digest.hexdigest()}
    except FileNotFoundError:
        raise TaskError('file_missing', permanent=True) from None
    except OSError:
        raise TaskError('file_io') from None


async def inspect_file(data, session_factory, config):
    try:
        payload = FileInspectPayload.model_validate(data)
    except ValidationError:
        raise TaskError('handler_error', permanent=True) from None
    async with session_factory() as db:
        file = await db.get(File, payload.file_id)
        if file is None:
            raise TaskError('file_missing', permanent=True)
        if file.file_hash != payload.expected_hash or file.file_size != payload.expected_size:
            raise TaskError('file_changed', permanent=True)
        path = file.file_path
    cancelled = threading.Event()
    try:
        return await asyncio.to_thread(inspect_bytes, path, config.UPLOAD_DIR, payload, cancelled)
    finally:
        cancelled.set()

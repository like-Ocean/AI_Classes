import asyncio
from contextlib import asynccontextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID, uuid4
from types import SimpleNamespace

from helpers.jobs.job_helper import TaskError
from .summary_helper import LectureSummaryDocument, SummaryDraft, SummaryProgress, provider_model, summary_key, summary_path


def cache_name(payload):
    return hashlib.sha256(summary_key(payload.transcription_id, payload.transcription_sha256, payload.profile).encode()).hexdigest()


@asynccontextmanager
async def summary_lock(root, payload):
    directory = Path(root) / 'summary-locks'
    directory.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(directory / f'{cache_name(payload)}.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(0.1)
        yield
    finally:
        os.close(descriptor)


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{uuid4().hex}.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        for directory in (path.parent, path.parent.parent):
            descriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def _progress_path(root, payload):
    return Path(root) / 'summary-progress' / f'{cache_name(payload)}.json'


def read_progress(root, payload, config):
    path = _progress_path(root, payload)
    try:
        if not path.exists():
            return SummaryProgress()
        if path.is_symlink() or path.stat().st_size > config.SUMMARY_MAX_OUTPUT_BYTES:
            raise ValueError('Invalid progress size')
        progress = SummaryProgress.model_validate_json(path.read_bytes())
        if progress.requests < len(progress.nodes) or progress.requests > 512 or len(progress.nodes) > 512:
            raise ValueError('Invalid progress budget')
        return progress
    except (OSError, ValueError):
        raise TaskError('summary_checkpoint_invalid', permanent=True) from None


def write_progress(root, payload, progress, config):
    data = progress.model_dump_json().encode()
    if len(data) > config.SUMMARY_MAX_OUTPUT_BYTES:
        raise TaskError('summary_limit', permanent=True)
    atomic_write(_progress_path(root, payload), data)


def read_summary(artifact, root, config):
    path = summary_path(root, artifact.relative_path)
    if path.is_symlink() or not 0 < path.stat().st_size <= config.SUMMARY_MAX_OUTPUT_BYTES:
        raise ValueError('Invalid summary size')
    data = path.read_bytes()
    if len(data) != artifact.size_bytes or hashlib.sha256(data).hexdigest() != artifact.sha256:
        raise ValueError('Invalid summary checksum')
    document = LectureSummaryDocument.model_validate_json(data)
    if (document.transcription_id, document.transcription_sha256, document.profile, len(document.chapters)) != (
        artifact.transcription_id, artifact.transcription_sha256, artifact.profile, artifact.chapter_count):
        raise ValueError('Invalid summary identity')
    return document


def load_cached(root, payload, config):
    try:
        path = Path(root) / 'summary-cache' / f'{cache_name(payload)}.json'
        if path.stat().st_size > 16384:
            return None
        metadata = json.loads(path.read_bytes())
        artifact = SimpleNamespace(**metadata)
        artifact.transcription_id = UUID(artifact.transcription_id)
        document = read_summary(artifact, root, config)
        draft = SummaryDraft(**metadata, document=document)
        if (draft.source_file_id, draft.transcription_id, draft.transcription_sha256, draft.profile) != (
            payload.file_id, payload.transcription_id, payload.transcription_sha256, payload.profile):
            return None
        return draft
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def persist_summary(root, payload, document, requests, config):
    artifact_id = uuid4()
    relative_path = f'summaries/{artifact_id.hex}.json'
    data = document.model_dump_json().encode()
    if len(data) > config.SUMMARY_MAX_OUTPUT_BYTES:
        raise TaskError('summary_limit', permanent=True)
    atomic_write(Path(root) / relative_path, data)
    draft = SummaryDraft(id=artifact_id, source_file_id=payload.file_id, transcription_id=payload.transcription_id,
        transcription_sha256=payload.transcription_sha256, profile=payload.profile, relative_path=relative_path,
        sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data), chapter_count=len(document.chapters),
        request_count=requests, provider=config.AI_PROVIDER, model=provider_model(config), document=document)
    atomic_write(Path(root) / 'summary-cache' / f'{cache_name(payload)}.json', draft.model_dump_json().encode())
    return draft

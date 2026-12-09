import asyncio
from contextlib import asynccontextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from helpers.jobs.job_helper import TaskError
from .transcription_helper import TranscriptionDocument, TranscriptionDraft, transcript_path, transcription_key


def _name(payload):
    return hashlib.sha256(transcription_key(payload.file_id, payload.expected_hash, payload.expected_size, payload.profile).encode()).hexdigest()


@asynccontextmanager
async def transcription_lock(root, payload):
    directory = Path(root) / 'transcription-locks'
    directory.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(directory / f'{_name(payload)}.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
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


def read_document(path, config):
    if path.is_symlink() or not 0 < path.stat().st_size <= config.TRANSCRIPTION_MAX_OUTPUT_BYTES:
        raise TaskError('transcription_limit', permanent=True)
    document = TranscriptionDocument.model_validate_json(path.read_bytes())
    if (document.duration_seconds > config.TRANSCRIPTION_MAX_DURATION_SECONDS or
        len(document.segments) > config.TRANSCRIPTION_MAX_SEGMENTS or
        len(document.text) > config.TRANSCRIPTION_MAX_TEXT_CHARS):
        raise TaskError('transcription_limit', permanent=True)
    return document


def load_cached(root, payload, config):
    try:
        manifest = Path(root) / 'transcription-cache' / f'{_name(payload)}.json'
        if manifest.stat().st_size > 16384:
            return None
        metadata = json.loads(manifest.read_bytes())
        path = transcript_path(root, metadata['relative_path'])
        document = read_document(path, config)
        draft = TranscriptionDraft(**metadata, document=document)
        if ((draft.source_file_id, draft.source_hash, draft.source_size, draft.profile) !=
            (payload.file_id, payload.expected_hash, payload.expected_size, payload.profile)):
            return None
        if path.stat().st_size != draft.size_bytes or hashlib.sha256(path.read_bytes()).hexdigest() != draft.sha256:
            return None
        if (draft.segment_count, draft.duration_seconds, draft.language) != (len(document.segments), document.duration_seconds, document.language):
            return None
        return draft
    except (OSError, ValueError, KeyError, TypeError, TaskError):
        return None


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{uuid4().hex}.tmp')
    try:
        with temporary.open('xb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def persist_transcript(root, payload, document):
    artifact_id = uuid4()
    relative_path = f'transcriptions/{artifact_id.hex}.json'
    data = document.model_dump_json().encode()
    _atomic_write(Path(root) / relative_path, data)
    draft = TranscriptionDraft(id=artifact_id, source_file_id=payload.file_id, source_hash=payload.expected_hash,
        source_size=payload.expected_size, profile=payload.profile, relative_path=relative_path,
        sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data), segment_count=len(document.segments),
        duration_seconds=document.duration_seconds, language=document.language, document=document)
    _atomic_write(Path(root) / 'transcription-cache' / f'{_name(payload)}.json', draft.model_dump_json().encode())
    return draft

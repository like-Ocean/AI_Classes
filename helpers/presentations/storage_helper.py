import asyncio
from contextlib import asynccontextmanager
import fcntl
import os
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError
from helpers.jobs.job_helper import TaskError
from helpers.files.integrity_helper import file_digest, copy_verified_source
from .presentation_helper import PresentationDraft, artifact_path, cache_name
from .validation_helper import validate_pdf


@asynccontextmanager
async def conversion_lock(root, payload):
    directory = Path(root).resolve() / 'locks'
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


def load_cached(root, payload, config):
    manifest = Path(root).resolve() / 'cache' / f'{cache_name(payload)}.json'
    try:
        if manifest.stat().st_size > 16384:
            return None
        draft = PresentationDraft.model_validate_json(manifest.read_text())
        if (draft.source_file_id, draft.source_hash, draft.source_size, draft.converter_version) != (
            payload.file_id, payload.expected_hash, payload.expected_size, payload.converter_version):
            return None
        if draft.page_count > config.PRESENTATION_MAX_SLIDES:
            return None
        path = artifact_path(root, draft.relative_path)
        validate_pdf(path, draft.page_count, config.PRESENTATION_MAX_OUTPUT_BYTES)
        if path.stat().st_size != draft.size_bytes or file_digest(path) != draft.sha256:
            return None
        return draft
    except (OSError, ValueError, ValidationError, TaskError):
        return None


def persist_pdf(root, pdf_path, payload, pages):
    root = Path(root).resolve()
    (root / 'artifacts').mkdir(parents=True, exist_ok=True)
    (root / 'cache').mkdir(parents=True, exist_ok=True)
    artifact_id = uuid4()
    relative_path = f'artifacts/{artifact_id.hex}.pdf'
    target = root / relative_path
    # Move is atomic on the processed volume; /work may be a separate tmpfs.
    temporary = target.with_suffix('.part')
    try:
        with pdf_path.open('rb') as source, temporary.open('xb') as output:
            import shutil
            shutil.copyfileobj(source, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
        draft = PresentationDraft(id=artifact_id, source_file_id=payload.file_id,
            source_hash=payload.expected_hash, source_size=payload.expected_size,
            converter_version=payload.converter_version, relative_path=relative_path,
            sha256=file_digest(target), size_bytes=target.stat().st_size, page_count=pages)
        manifest = root / 'cache' / f'{cache_name(payload)}.json'
        manifest_tmp = manifest.with_name(f'{manifest.name}.{artifact_id.hex}.tmp')
        with manifest_tmp.open('x') as output:
            output.write(draft.model_dump_json())
            output.flush()
            os.fsync(output.fileno())
        os.replace(manifest_tmp, manifest)
        return draft
    finally:
        temporary.unlink(missing_ok=True)

from pathlib import Path
import shutil
from pydantic import ValidationError

from helpers.jobs.job_helper import TaskError
from helpers.jobs.thread_helper import run_blocking
from helpers.summaries.generation_helper import generate_summary
from helpers.summaries.storage_helper import load_cached, persist_summary, summary_lock
from helpers.summaries.summary_helper import SummaryPayload, provider_model, split_transcription, summary_profile
from helpers.transcriptions.transcription_helper import transcription_profile
from helpers.summaries.source_helper import read_source
from models import File, TranscriptionArtifact


async def summarize_lecture(data, session_factory, config):
    try:
        payload = SummaryPayload.model_validate(data)
    except ValidationError:
        raise TaskError('invalid_payload', permanent=True) from None
    if payload.profile != summary_profile(config) or not 0 < len(provider_model(config)) <= 255:
        raise TaskError('summary_profile', permanent=True)
    async with session_factory() as db:
        artifact = await db.get(TranscriptionArtifact, payload.transcription_id)
        source = await db.get(File, payload.file_id)
        if (artifact is None or source is None or artifact.source_file_id != source.id or
            artifact.sha256 != payload.transcription_sha256 or artifact.profile != transcription_profile(config) or
            (artifact.source_hash, artifact.source_size) != (source.file_hash, source.file_size)):
            raise TaskError('summary_source_changed', permanent=True)
    try:
        document = await run_blocking(read_source, artifact, config)
        chunks = split_transcription(document, config)
    except TaskError as error:
        if error.code in ('summary_limit', 'summary_empty'):
            raise
        raise TaskError('summary_source_changed', permanent=True) from None
    except (OSError, ValueError):
        raise TaskError('summary_source_changed', permanent=True) from None
    root = Path(config.PROCESSED_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    async with summary_lock(root, payload):
        cached = await run_blocking(load_cached, root, payload, config)
        if cached is not None:
            return cached
        if shutil.disk_usage(root).free < config.PRESENTATION_MIN_FREE_BYTES:
            raise TaskError('storage_full')
        try:
            summary, requests = await generate_summary(root, payload, chunks, document, config)
            return await run_blocking(persist_summary, root, payload, summary, requests, config)
        except OSError as error:
            raise TaskError('storage_full' if error.errno == 28 else 'file_io') from None

from pathlib import Path
import shutil
import tempfile
from threading import Event
from pydantic import ValidationError

from helpers.jobs.job_helper import TaskError
from helpers.jobs.thread_helper import run_blocking
from helpers.files.integrity_helper import copy_verified_source
from helpers.transcriptions.process_helper import recognize
from helpers.transcriptions.storage_helper import load_cached, persist_transcript, read_document, transcription_lock
from helpers.transcriptions.transcription_helper import TranscriptionPayload, is_media, transcription_profile
from models import File


async def transcribe_audio(data, session_factory, config):
    try:
        payload = TranscriptionPayload.model_validate(data)
    except ValidationError:
        raise TaskError('invalid_payload', permanent=True) from None
    if payload.profile != transcription_profile(config):
        raise TaskError('transcription_profile', permanent=True)
    async with session_factory() as db:
        file = await db.get(File, payload.file_id)
        if file is None:
            raise TaskError('file_missing', permanent=True)
        if (file.file_hash, file.file_size) != (payload.expected_hash, payload.expected_size):
            raise TaskError('file_changed', permanent=True)
        if not is_media(file.original_filename):
            raise TaskError('invalid_media', permanent=True)
        source = Path(file.file_path).resolve()
    if not source.is_relative_to(Path(config.UPLOAD_DIR).resolve()) or not source.is_file():
        raise TaskError('invalid_file_path', permanent=True)
    root = Path(config.PROCESSED_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    async with transcription_lock(root, payload):
        cached = await run_blocking(load_cached, root, payload, config)
        if cached is not None:
            return cached
        parent = Path(config.TRANSCRIPTION_WORK_DIR).resolve()
        parent.mkdir(parents=True, exist_ok=True)
        for directory in (root, parent):
            if shutil.disk_usage(directory).free < config.PRESENTATION_MIN_FREE_BYTES:
                raise TaskError('storage_full')
        work = Path(tempfile.mkdtemp(prefix='transcription-', dir=parent))
        cancelled = Event()
        try:
            await run_blocking(copy_verified_source, source, work / 'source', payload, cancelled)
            output = await recognize(work, config)
            document = await run_blocking(read_document, output, config)
            return await run_blocking(persist_transcript, root, payload, document)
        except ValidationError:
            raise TaskError('invalid_transcription', permanent=True) from None
        except OSError as error:
            raise TaskError('storage_full' if error.errno == 28 else 'file_io') from None
        finally:
            cancelled.set()
            shutil.rmtree(work, ignore_errors=True)

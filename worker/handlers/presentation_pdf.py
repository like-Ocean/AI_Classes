from pathlib import Path
import shutil
import tempfile
from threading import Event

from pydantic import ValidationError
from models import File
from helpers.jobs.job_helper import TaskError
from helpers.jobs.thread_helper import run_blocking as _thread
from helpers.presentations.converter_helper import run_converter
from helpers.presentations.presentation_helper import PresentationPayload
from helpers.presentations.storage_helper import conversion_lock, copy_verified_source, load_cached, persist_pdf
from helpers.presentations.validation_helper import validate_pdf, validate_pptx


async def convert_presentation(data, session_factory, config):
    try:
        payload = PresentationPayload.model_validate(data)
    except ValidationError:
        raise TaskError('invalid_payload', permanent=True) from None
    if payload.converter_version != config.PRESENTATION_CONVERTER_VERSION:
        raise TaskError('converter_version', permanent=True)
    async with session_factory() as db:
        file = await db.get(File, payload.file_id)
        if file is None:
            raise TaskError('file_missing', permanent=True)
        if (file.file_hash, file.file_size) != (payload.expected_hash, payload.expected_size):
            raise TaskError('file_integrity', permanent=True)
        if Path(file.original_filename).suffix.lower() != '.pptx':
            raise TaskError('invalid_presentation', permanent=True)
        source = Path(file.file_path).resolve()
    if not source.is_relative_to(Path(config.UPLOAD_DIR).resolve()) or not source.is_file():
        raise TaskError('file_missing', permanent=True)
    root = Path(config.PROCESSED_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    async with conversion_lock(root, payload):
        cached = await _thread(load_cached, root, payload, config)
        if cached is not None:
            return cached
        parent = Path(config.PRESENTATION_WORK_DIR).resolve()
        parent.mkdir(parents=True, exist_ok=True)
        for directory in (root, parent):
            if shutil.disk_usage(directory).free < config.PRESENTATION_MIN_FREE_BYTES:
                raise TaskError('storage_full')
        work = Path(tempfile.mkdtemp(prefix='presentation-', dir=parent))
        cancelled = Event()
        try:
            await _thread(copy_verified_source, source, work / 'source.pptx', payload, cancelled)
            pages = await _thread(validate_pptx, work / 'source.pptx', config.PRESENTATION_MAX_SLIDES)
            output = await run_converter(work, config)
            await _thread(validate_pdf, output, pages, config.PRESENTATION_MAX_OUTPUT_BYTES)
            return await _thread(persist_pdf, root, output, payload, pages)
        except OSError as error:
            raise TaskError('storage_full' if error.errno == 28 else 'file_missing') from None
        finally:
            cancelled.set()
            shutil.rmtree(work, ignore_errors=True)

from helpers.jobs.job_helper import TaskError
from .transcription_helper import TranscriptionDocument


def read_document(path, config):
    if path.is_symlink() or not 0 < path.stat().st_size <= config.TRANSCRIPTION_MAX_OUTPUT_BYTES:
        raise TaskError('transcription_limit', permanent=True)
    document = TranscriptionDocument.model_validate_json(path.read_bytes())
    if (document.duration_seconds > config.TRANSCRIPTION_MAX_DURATION_SECONDS or
        len(document.segments) > config.TRANSCRIPTION_MAX_SEGMENTS or
        len(document.text) > config.TRANSCRIPTION_MAX_TEXT_CHARS):
        raise TaskError('transcription_limit', permanent=True)
    return document

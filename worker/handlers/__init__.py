from .file_inspect import inspect_file

from .presentation_pdf import convert_presentation

from .transcribe_audio import transcribe_audio as handle_audio

from .lecture_summary import summarize_lecture
from .storage_cleanup import cleanup_storage

HANDLERS = {'file.inspect': inspect_file, 'presentation.pdf': convert_presentation, 'audio.transcribe': handle_audio, 'lecture.summary': summarize_lecture,
            'storage.cleanup': cleanup_storage}

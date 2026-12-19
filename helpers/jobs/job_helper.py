ERROR_MESSAGES = {
    'invalid_document': 'Document is invalid or cannot be parsed',
    'document_limit': 'Document exceeds extraction limits',
    'document_empty': 'No readable text was found',
    'storage_configuration': 'Storage cleanup requires distinct non-overlapping directories that do not contain the application root',
    'worker_lost': 'Worker lease expired; execution was interrupted',
    'worker_shutdown': 'Worker stopped before completing the task',
    'timeout': 'Task exceeded its execution timeout',
    'file_missing': 'File is no longer available',
    'file_changed': 'File metadata changed after the task was created',
    'file_integrity': 'File contents do not match the stored hash or size',
    'invalid_file_path': 'File is outside the managed storage',
    'file_io': 'File could not be read',
    'invalid_payload': 'Task payload is invalid',
    'handler_error': 'Task handler failed',
    'summary_source_changed': 'Source transcription is no longer available or changed',
    'summary_empty': 'Transcription contains no text to summarize',
    'summary_limit': 'Lecture summary exceeds processing limits',
    'summary_request_limit': 'Lecture summary AI request budget is exhausted',
    'summary_profile': 'Worker does not support this summary profile',
    'summary_ai_error': 'AI summary request failed or returned invalid data',
    'summary_checkpoint_invalid': 'Summary progress cache is invalid; manual review required',
    'invalid_summary': 'Stored lecture summary is invalid',
    'invalid_media': 'File does not contain supported audio',
    'transcription_limit': 'Audio or transcription exceeds processing limits',
    'transcription_failed': 'Audio transcription failed',
    'transcription_profile': 'Worker does not support this transcription profile',
    'model_unavailable': 'Speech recognition model is unavailable',
    'invalid_transcription': 'Speech recognition output is invalid',
    'invalid_presentation': 'File is not a supported PPTX presentation',
    'unsupported_presentation': 'Presentation contains unsupported active or external content',
    'presentation_limit': 'Presentation exceeds processing limits',
    'converter_unavailable': 'Presentation converter is unavailable',
    'converter_failed': 'Presentation conversion failed',
    'converter_version': 'Worker does not support this converter profile',
    'invalid_pdf': 'Converter did not produce a complete valid PDF',
    'storage_full': 'Not enough space for presentation processing',
}


class TaskError(Exception):
    def __init__(self, code='handler_error', *, permanent=False):
        self.code = code if code in ERROR_MESSAGES else 'handler_error'
        self.permanent = permanent
        super().__init__(ERROR_MESSAGES[self.code])

from dataclasses import dataclass
from uuid import UUID
from schemas.jobs import JobResponse

ERROR_MESSAGES = {
    'worker_lost': 'Worker lease expired; execution was interrupted',
    'worker_shutdown': 'Worker stopped before completing the task',
    'timeout': 'Task exceeded its execution timeout',
    'file_missing': 'File is no longer available',
    'file_changed': 'File metadata changed after the task was created',
    'file_integrity': 'File contents do not match the stored hash or size',
    'invalid_file_path': 'File is outside the managed storage',
    'file_io': 'File could not be read',
    'handler_error': 'Task handler failed',
}


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    type: str
    payload: dict
    number: int
    token: UUID


class TaskError(Exception):
    def __init__(self, code='handler_error', *, permanent=False):
        self.code = code if code in ERROR_MESSAGES else 'handler_error'
        self.permanent = permanent
        super().__init__(ERROR_MESSAGES[self.code])


class LeaseLost(Exception):
    pass


def retry_delay(attempts, base_seconds):
    return min(base_seconds * 2 ** min(max(attempts - 1, 0), 16), 300)


def job_response(job):
    return JobResponse(
        task_id=job.id, type=job.type, file_id=job.file_id, status=job.status,
        attempts=job.attempts, max_attempts=job.max_attempts, result=job.result,
        error_code=job.error_code, error=job.error, created_at=job.created_at,
        available_at=job.available_at, started_at=job.started_at, finished_at=job.finished_at,
    )

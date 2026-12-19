from schemas.jobs.jobs import JobResponse


def job_response(job):
    return JobResponse(
        task_id=job.id, type=job.type, file_id=job.file_id, status=job.status,
        attempts=job.attempts, max_attempts=job.max_attempts, result=job.result,
        error_code=job.error_code, error=job.error, created_at=job.created_at,
        available_at=job.available_at, started_at=job.started_at, finished_at=job.finished_at,
    )

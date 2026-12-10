from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel


class JobResponse(BaseModel):
    task_id: UUID
    type: str
    file_id: int | None
    status: Literal['pending', 'processing', 'done', 'failed']
    attempts: int
    max_attempts: int
    result: dict | None
    error_code: str | None
    error: str | None
    created_at: datetime
    available_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class WorkerResponse(BaseModel):
    id: str
    concurrency: int
    last_seen_at: datetime


class StorageResponse(BaseModel):
    free_bytes: int | None
    total_bytes: int | None


class QueueMetricsResponse(BaseModel):
    statuses: dict[str, int]
    queue_depth: int
    ready_jobs: int
    expired_leases: int
    oldest_pending_age_seconds: float
    successful_attempt_p95_ms_24h: float | None
    failed_attempts_24h: int
    active_workers: int
    workers: list[WorkerResponse]
    storage: StorageResponse

from uuid import UUID
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_admin, get_current_teacher
from models import User
from schemas.jobs.jobs import JobResponse, QueueMetricsResponse
from service import job_service

jobs_router = APIRouter(prefix='/jobs', tags=['Jobs'])


@jobs_router.get('/metrics', response_model=QueueMetricsResponse, summary='Queue and worker metrics (admin)')
async def get_metrics(
    current_admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    return await job_service.queue_metrics(db)


@jobs_router.post(
    '/files/{file_id}/inspect', response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED, summary='Enqueue a file integrity inspection'
)
async def inspect_file(
    file_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await job_service.enqueue_file_inspection(file_id, current_teacher, db)


@jobs_router.get('/{task_id}', response_model=JobResponse, summary='Get task status')
async def get_job(
    task_id: UUID,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await job_service.get_job(task_id, current_teacher, db)


@jobs_router.post(
    '/{task_id}/retry', response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED, summary='Retry a failed task'
)
async def retry_job(
    task_id: UUID,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await job_service.retry_job(task_id, current_teacher, db)

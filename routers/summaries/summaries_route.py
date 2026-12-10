from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_teacher, get_current_user
from models import User
from schemas.jobs.jobs import JobResponse
from schemas.files.summaries import LectureSummaryResponse, SummaryStatusResponse
from service import summary_service

summaries_router = APIRouter(prefix='/files', tags=['Lecture summaries'])


@summaries_router.post(
    '/{file_id}/summary', response_model=JobResponse, status_code=202,
    summary='Explicitly request a lecture summary from a completed transcription'
)
async def request_summary(
    file_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await summary_service.enqueue_summary(file_id, current_teacher, db)


@summaries_router.get('/{file_id}/summary', response_model=SummaryStatusResponse, summary='Get lecture summary status')
async def get_summary_status(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await summary_service.summary_status(file_id, current_user, db)


@summaries_router.get('/{file_id}/summary/result', response_model=LectureSummaryResponse, summary='Read private lecture notes and chapters')
async def get_summary_result(
    file_id: int,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    result = await summary_service.get_summary(file_id, current_user, db)
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return result

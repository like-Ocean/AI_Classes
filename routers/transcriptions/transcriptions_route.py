from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_teacher, get_current_user
from models import User
from schemas.jobs import JobResponse
from schemas.transcriptions import TranscriptionResultResponse, TranscriptionStatusResponse
from service import transcription_service

transcriptions_router = APIRouter(prefix='/files', tags=['Transcriptions'])


@transcriptions_router.post(
    '/{file_id}/transcription', response_model=JobResponse,
    status_code=202, summary='Enqueue audio/video transcription'
)
async def request_transcription(
    file_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await transcription_service.enqueue_transcription(file_id, current_teacher, db)


@transcriptions_router.get(
    '/{file_id}/transcription', response_model=TranscriptionStatusResponse,
    summary='Get transcription status'
)
async def get_transcription_status(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await transcription_service.transcription_status(file_id, current_user, db)


@transcriptions_router.get(
    '/{file_id}/transcription/result', response_model=TranscriptionResultResponse,
    summary='Read private transcript and timestamped segments'
)
async def get_transcription_result(
    file_id: int,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    document = await transcription_service.get_transcription(file_id, current_user, db)
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return TranscriptionResultResponse.model_validate(document.model_dump())

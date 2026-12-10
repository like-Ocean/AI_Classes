import os

from fastapi import APIRouter, Depends, HTTPException, status, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_teacher, get_current_user
from models import User
from core.config import settings
from helpers.storage.quota_helper import quota_usage
from schemas.files.storage import StorageQuotaResponse
from service import file_access_service, presentation_service
from schemas.jobs.jobs import JobResponse
from schemas.files.presentations import PresentationStatusResponse

files_router = APIRouter(prefix="/files", tags=["Files"])


@files_router.get("/storage", response_model=StorageQuotaResponse, summary="Get your storage usage and upload reservations")
async def get_storage_quota(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    response.headers['Cache-Control'] = 'private, no-store'
    return await quota_usage(current_user.id, db, settings)


@files_router.get("/{file_id}/download", summary="Download a file (access-controlled)")
async def download_file(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    file = await file_access_service.get_downloadable_file(file_id, current_user, db)
    if not os.path.isfile(file.file_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="File not found on disk"
        )
    return FileResponse(
        file.file_path,
        media_type=file.mime_type,
        filename=file.original_filename,
    )


@files_router.post("/{file_id}/presentation", response_model=JobResponse, status_code=202, summary="Request PPTX conversion to PDF")
async def convert_presentation(
    file_id: int,
    current_user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await presentation_service.enqueue_conversion(file_id, current_user, db)


@files_router.get("/{file_id}/presentation", response_model=PresentationStatusResponse, summary="Get presentation conversion status")
async def get_presentation_status(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await presentation_service.presentation_status(file_id, current_user, db)


@files_router.get("/{file_id}/presentation/pdf", summary="View converted PDF (access-controlled, supports Range)")
async def get_presentation_pdf(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    path = await presentation_service.presentation_pdf(file_id, current_user, db)
    return FileResponse(
        path, media_type="application/pdf", filename=f"presentation-{file_id}.pdf",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )

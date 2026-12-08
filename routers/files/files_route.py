import os

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_user
from models import User
from service import file_access_service

files_router = APIRouter(prefix="/files", tags=["Files"])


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

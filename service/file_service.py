import os
import hashlib
from uuid import uuid4
import aiofiles
from pathlib import Path
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from fastapi import UploadFile, HTTPException, status
from models import File, MaterialFile
from core.config import settings
from core.time_utils import utcnow


def get_file_hash(content: bytes):
    return hashlib.sha256(content).hexdigest()


def get_unique_filename(original_filename: str, file_hash: str):
    timestamp = utcnow().strftime("%Y%m%d_%H%M%S")
    ext = Path(original_filename).suffix
    return f"{timestamp}_{file_hash[:16]}_{uuid4().hex}{ext}"


async def validate_file(file: UploadFile, allow_any_extension: bool = False):
    ext = Path(file.filename).suffix.lower()
    if not allow_any_extension and ext not in settings.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File extension {ext} is not allowed. Allowed: {', '.join(settings.ALLOWED_EXTENSIONS)}"
        )

    file_size = 0
    chunk_size = 1024 * 1024

    await file.seek(0)
    while chunk := await file.read(chunk_size):
        file_size += len(chunk)
        if file_size > settings.MAX_FILE_SIZE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File size exceeds maximum allowed size of {settings.MAX_FILE_SIZE / (1024 * 1024)} MB"
            )

    await file.seek(0)


async def save_file(file: UploadFile, db: AsyncSession, allow_any_extension: bool = False, *, uploaded_by: int) -> File:
    await validate_file(file, allow_any_extension=allow_any_extension)

    content = await file.read()
    await file.seek(0)

    file_hash = get_file_hash(content)

    result = await db.execute(
        select(File).where(File.file_hash == file_hash, File.uploaded_by == uploaded_by).order_by(File.id).limit(1)
    )
    existing_file = result.scalar_one_or_none()

    if existing_file:
        download_url = f"/api/files/{existing_file.id}/download"
        if existing_file.file_url != download_url:
            existing_file.file_url = download_url
            await db.commit()
            await db.refresh(existing_file)
        return existing_file

    upload_path = Path(settings.UPLOAD_DIR)
    upload_path.mkdir(parents=True, exist_ok=True)

    unique_filename = get_unique_filename(file.filename, file_hash)
    file_path = upload_path / unique_filename

    async with aiofiles.open(file_path, 'wb') as f:
        await f.write(content)

    db_file = File(
        uploaded_by=uploaded_by,
        filename=unique_filename,
        original_filename=file.filename,
        file_path=str(file_path),
        file_url="",
        file_size=len(content),
        mime_type=file.content_type or "application/octet-stream",
        file_hash=file_hash
    )

    db.add(db_file)
    await db.commit()
    await db.refresh(db_file)

    db_file.file_url = f"/api/files/{db_file.id}/download"
    await db.commit()
    await db.refresh(db_file)

    return db_file


async def delete_file(file_id: int, db: AsyncSession):
    result = await db.execute(
        select(File).where(File.id == file_id)
    )
    file = result.scalar_one_or_none()

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found"
        )

    result = await db.execute(
        select(MaterialFile).where(MaterialFile.file_id == file_id)
    )
    if result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete file that is attached to materials"
        )

    file_path = Path(file.file_path)
    if file_path.exists():
        file_path.unlink()

    await db.delete(file)
    await db.commit()

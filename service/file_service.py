import hashlib
from uuid import uuid4
from pathlib import Path
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from fastapi import UploadFile, HTTPException, status
from models import File, MaterialFile, CourseDraftFile, CourseVersionFile, User, HomeworkSubmissionFile, CourseTheme, Job
from core.config import settings
from core.time_utils import utcnow
from helpers.storage.lock_helper import storage_guard
from helpers.storage.quota_helper import require_capacity
from helpers.storage.file_helper import write_source
from helpers.jobs.thread_helper import run_blocking
from helpers.uploads.storage_helper import ensure_space, storage_http_error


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

    await db.scalar(select(User).where(User.id == uploaded_by).with_for_update(key_share=True))

    async with storage_guard(settings.UPLOAD_DIR):
        return await _save_file_locked(file, db, content, file_hash, uploaded_by)


async def _save_file_locked(file, db, content, file_hash, uploaded_by):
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

    await require_capacity(uploaded_by, len(content), db, settings)

    upload_path = Path(settings.UPLOAD_DIR)
    upload_path.mkdir(parents=True, exist_ok=True)

    unique_filename = get_unique_filename(file.filename, file_hash)
    file_path = upload_path / unique_filename

    try:
        await run_blocking(ensure_space, upload_path, settings, len(content))
        await run_blocking(write_source, file_path, content)
    except OSError as error:
        raise storage_http_error(error) from None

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
    await db.flush()
    db_file.file_url = f"/api/files/{db_file.id}/download"
    await db.commit()
    await db.refresh(db_file)

    return db_file


async def delete_file(file_id: int, db: AsyncSession):
    result = await db.execute(
        select(File).where(File.id == file_id).with_for_update()
    )
    file = result.scalar_one_or_none()

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found"
        )

    attached = await db.scalar(select(MaterialFile.id).where(MaterialFile.file_id == file_id).limit(1))
    if attached is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete file that is attached to materials"
        )

    references = (
        select(CourseDraftFile.file_id).where(CourseDraftFile.file_id == file_id),
        select(CourseVersionFile.file_id).where(CourseVersionFile.file_id == file_id),
        select(HomeworkSubmissionFile.id).where(HomeworkSubmissionFile.file_id == file_id),
        select(CourseTheme.course_id).where(CourseTheme.logo_file_id == file_id),
        select(Job.id).where(Job.file_id == file_id, Job.status.in_(('pending', 'processing'))),
    )
    for statement in references:
        if await db.scalar(statement.limit(1)) is not None:
            raise HTTPException(400, "Cannot delete a file in use")

    file_path = Path(file.file_path)
    if file_path.exists():
        file_path.unlink()

    await db.delete(file)
    await db.commit()

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_teacher
from models import User
from schemas.courses.course_theme import CourseThemeResponse, CourseThemeUpdate
from service import course_theme_service

theme_router = APIRouter(prefix="/courses", tags=["Course theme"])


@theme_router.get("/{course_id}/theme", response_model=CourseThemeResponse)
async def get_theme(course_id: int, db: AsyncSession = Depends(get_db)):
    """Public branding, matching the public course catalog."""
    return await course_theme_service.get_theme(course_id, db)


@theme_router.put("/{course_id}/theme", response_model=CourseThemeResponse)
async def set_theme(course_id: int, data: CourseThemeUpdate,
                    user: User = Depends(get_current_teacher), db: AsyncSession = Depends(get_db)):
    return await course_theme_service.set_theme(course_id, data, user, db)


@theme_router.delete("/{course_id}/theme", response_model=CourseThemeResponse)
async def reset_theme(course_id: int, user: User = Depends(get_current_teacher),
                      db: AsyncSession = Depends(get_db)):
    return await course_theme_service.reset_theme(course_id, user, db)


@theme_router.get("/{course_id}/theme/logo")
async def get_logo(course_id: int, db: AsyncSession = Depends(get_db)):
    file, media_type = await course_theme_service.get_logo(course_id, db)
    return FileResponse(file.file_path, media_type=media_type,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})

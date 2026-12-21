import asyncio
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.time_utils import utcnow
from helpers.course_theme.formatters import theme_response
from helpers.course_theme.logo_helper import verify_logo
from models import Course, CourseTheme, File, User
from schemas.courses.course_theme import CourseThemeResponse, CourseThemeUpdate
from service.course_service import check_course_access
from service.file_access_service import require_file_attachment_access


async def require_course(course_id: int, db: AsyncSession):
    if await db.get(Course, course_id) is None:
        raise HTTPException(404, "Course not found")


async def get_theme(course_id: int, db: AsyncSession) -> CourseThemeResponse:
    await require_course(course_id, db)
    return theme_response(course_id, await db.get(CourseTheme, course_id))


async def set_theme(course_id: int, data: CourseThemeUpdate, user: User, db: AsyncSession):
    await check_course_access(course_id, user, db, allow_admin=True)
    media_type = None
    if data.logo_file_id is not None:
        file = await db.scalar(select(File).where(File.id == data.logo_file_id).with_for_update())
        if file is None:
            raise HTTPException(404, "Logo file not found")
        # Keep the existing association stable until the palette update commits.
        current_logo = await db.scalar(
            select(CourseTheme.logo_file_id)
            .where(CourseTheme.course_id == course_id, CourseTheme.logo_file_id == file.id)
            .with_for_update()
        )
        if current_logo is None:
            await require_file_attachment_access(file, user, db)
        media_type = await asyncio.to_thread(verify_logo, file.file_path)
    values = dict(course_id=course_id, schema_version=data.schema_version,
                  palette=data.palette.model_dump(), logo_file_id=data.logo_file_id,
                  logo_media_type=media_type, updated_by=user.id, updated_at=utcnow())
    statement = insert(CourseTheme).values(**values)
    statement = statement.on_conflict_do_update(
        index_elements=[CourseTheme.course_id],
        set_={key: value for key, value in values.items() if key != "course_id"},
    ).returning(CourseTheme)
    theme = (await db.scalars(statement, execution_options={"populate_existing": True})).one()
    await db.commit()
    return theme_response(course_id, theme)


async def reset_theme(course_id: int, user: User, db: AsyncSession):
    await check_course_access(course_id, user, db, allow_admin=True)
    await db.execute(delete(CourseTheme).where(CourseTheme.course_id == course_id))
    await db.commit()
    return theme_response(course_id, None)


async def get_logo(course_id: int, db: AsyncSession):
    await require_course(course_id, db)
    result = (await db.execute(
        select(File, CourseTheme.logo_media_type)
        .join(CourseTheme, CourseTheme.logo_file_id == File.id)
        .where(CourseTheme.course_id == course_id)
    )).first()
    if result is None or not Path(result[0].file_path).is_file():
        raise HTTPException(404, "Course logo not found")
    return result

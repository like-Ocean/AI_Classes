from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import (
    Course, CourseEditor, CourseEnrollment, File, HomeworkAssignment,
    HomeworkSubmission, HomeworkSubmissionFile, Material, MaterialFile,
    Module, Role, User
)
from models.common import RoleType
from models import CourseVersion, CourseVersionFile


async def get_file_or_404(file_id: int, db: AsyncSession) -> File:
    file = await db.scalar(select(File).where(File.id == file_id))
    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="File not found"
        )
    return file


async def _get_material_course_ids(file_id: int, db: AsyncSession) -> set[int]:
    rows = await db.scalars(
        select(Module.course_id)
        .select_from(MaterialFile)
        .join(Material, Material.id == MaterialFile.material_id)
        .join(Module, Module.id == Material.module_id)
        .join(Course, Course.id == Module.course_id)
        .where(MaterialFile.file_id == file_id)
    )
    historical = await db.scalars(select(CourseVersion.course_id).join(
        CourseVersionFile, CourseVersionFile.version_id == CourseVersion.id).where(CourseVersionFile.file_id == file_id))
    return set(rows.all()) | set(historical.all())


async def _get_homework_contexts(file_id: int, db: AsyncSession) -> set[tuple[int, int]]:
    rows = await db.execute(
        select(HomeworkAssignment.course_id, HomeworkSubmission.student_id)
        .select_from(HomeworkSubmissionFile)
        .join(
            HomeworkSubmission,
            HomeworkSubmission.id == HomeworkSubmissionFile.submission_id,
        )
        .join(
            HomeworkAssignment,
            HomeworkAssignment.id == HomeworkSubmission.assignment_id,
        )
        .join(Course, Course.id == HomeworkAssignment.course_id)
        .where(HomeworkSubmissionFile.file_id == file_id)
    )
    return {(course_id, student_id) for course_id, student_id in rows.all()}


async def _is_platform_admin(user: User, db: AsyncSession) -> bool:
    role = await db.scalar(select(Role.name).where(Role.id == user.active_role_id))
    return role == RoleType.admin


async def _is_course_staff(course_id: int, user: User, db: AsyncSession) -> bool:
    is_creator = await db.scalar(
        select(Course.id).where(Course.id == course_id, Course.creator_id == user.id)
    )
    if is_creator is not None:
        return True

    is_editor = await db.scalar(
        select(CourseEditor.id)
        .where(CourseEditor.course_id == course_id, CourseEditor.user_id == user.id)
        .limit(1)
    )
    return is_editor is not None


async def _is_course_enrolled(course_id: int, user: User, db: AsyncSession) -> bool:
    enrollment = await db.scalar(
        select(CourseEnrollment.id)
        .where(
            CourseEnrollment.course_id == course_id,
            CourseEnrollment.user_id == user.id,
        )
        .limit(1)
    )
    return enrollment is not None


async def get_downloadable_file(file_id: int, user: User, db: AsyncSession) -> File:
    file = await get_file_or_404(file_id, db)

    if await _is_platform_admin(user, db):
        return file

    if file.uploaded_by == user.id:
        return file

    material_course_ids = await _get_material_course_ids(file_id, db)
    for course_id in material_course_ids:
        if await _is_course_staff(course_id, user, db) or await _is_course_enrolled(
            course_id, user, db
        ):
            return file

    homework_ctx = await _get_homework_contexts(file_id, db)
    staff_cache: dict[int, bool] = {}
    for course_id, student_id in homework_ctx:
        if student_id == user.id:
            return file
        if course_id not in staff_cache:
            staff_cache[course_id] = await _is_course_staff(course_id, user, db)
        if staff_cache[course_id]:
            return file

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You don't have access to this file",
    )


async def require_file_attachment_access(file: File, user: User, db: AsyncSession) -> None:
    if file.uploaded_by == user.id or await _is_platform_admin(user, db):
        return
    for course_id in await _get_material_course_ids(file.id, db):
        if await _is_course_staff(course_id, user, db):
            return
    raise HTTPException(status_code=403, detail="You cannot attach this file")

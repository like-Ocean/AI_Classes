from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_admin, get_current_teacher
from models import User
from schemas.courses.course import CourseCreateRequest
from schemas.course_versions.versions import (
    CourseSnapshot, DraftGenerate, DraftResponse,
    DraftSave, RevisionRequest, VersionAction, VersionResponse
)
from service import course_version_service as versions

router = APIRouter(tags=['Course versions'])


@router.post('/course-drafts', response_model=DraftResponse, status_code=201)
async def create_course_draft(
    data: CourseCreateRequest, user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await versions.create(data, user, db)


@router.post('/courses/{course_id}/draft', response_model=DraftResponse)
async def open_course_draft(
    course_id: int, user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await versions.begin(course_id, user, db)


@router.get('/courses/{course_id}/draft', response_model=DraftResponse)
async def read_course_draft(
    course_id: int, user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await versions.read(course_id, user, db)


@router.put('/courses/{course_id}/draft', response_model=DraftResponse)
async def save_course_draft(
    course_id: int, data: DraftSave, user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await versions.save(course_id, data, user, db)


@router.post('/courses/{course_id}/versions/publish', response_model=VersionResponse, status_code=201)
async def publish_course(
    course_id: int, data: VersionAction, user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    return await versions.publish(course_id, data, user, db)


@router.get('/courses/{course_id}/versions', response_model=list[VersionResponse])
async def course_history(
    course_id: int, user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await versions.history(course_id, user, db)


@router.get('/courses/{course_id}/versions/{version_id}', response_model=CourseSnapshot)
async def preview_version(
    course_id: int, version_id: int, user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await versions.preview(course_id, version_id, user, db)


@router.post('/courses/{course_id}/versions/{version_id}/restore', response_model=VersionResponse, status_code=201)
async def restore_course(
    course_id: int, version_id: int, data: VersionAction,
    user: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)
):
    return await versions.publish(course_id, data, user, db, restore=version_id)



@router.post('/courses/{course_id}/draft/generate-test', response_model=DraftResponse)
async def generate_draft_test(
    course_id: int, data: DraftGenerate, user: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await versions.generate_test(course_id, data, user, db)


@router.post('/courses/{course_id}/versions/{version_id}/restore-theme', response_model=DraftResponse)
async def restore_theme(
    course_id: int, version_id: int, data: RevisionRequest,
    user: User = Depends(get_current_teacher), db: AsyncSession = Depends(get_db)
):
    return await versions.restore_theme(course_id, version_id, data, user, db)

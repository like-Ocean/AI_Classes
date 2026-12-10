from typing import Literal
from fastapi import APIRouter, Depends, Query, Response
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_teacher
from models import User
from schemas.users.auth import MessageResponse
from schemas.journal.journal import (
    AttendanceBulk, AttendancePage, AttendanceResult, GradeCreate, GradeResponse, GradeUpdate,
    HistoryResponse, JournalPage, SessionCreate, SessionResponse, SessionUpdate, StudentResponse,
)
from service import journal_service

journal_router = APIRouter(prefix='/courses/{course_id}/journal', tags=['Course journal'])


@journal_router.get('/students', response_model=JournalPage[StudentResponse])
async def list_students(
    course_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
):
    return await journal_service.list_students(course_id, current_teacher, db, page, page_size)


@journal_router.get('/sessions', response_model=JournalPage[SessionResponse])
async def list_sessions(
    course_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    starts_from: AwareDatetime | None = None,
    starts_before: AwareDatetime | None = None,
    include_deleted: bool = False,
):
    return await journal_service.list_sessions(course_id, current_teacher, db, page, page_size, starts_from, starts_before, include_deleted)


@journal_router.post('/sessions', response_model=SessionResponse, status_code=201)
async def create_session(
    course_id: int,
    data: SessionCreate,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.create_session(course_id, data, current_teacher, db)


@journal_router.get('/sessions/{session_id}', response_model=SessionResponse)
async def get_session(
    course_id: int,
    session_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    await journal_service.staff(course_id, current_teacher, db)
    return journal_service.session_data(await journal_service.session_record(course_id, session_id, db, include_deleted=True))


@journal_router.patch('/sessions/{session_id}', response_model=SessionResponse)
async def update_session(
    course_id: int,
    session_id: int,
    data: SessionUpdate,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.update_session(course_id, session_id, data, current_teacher, db)


@journal_router.delete('/sessions/{session_id}', response_model=SessionResponse)
async def delete_session(
    course_id: int,
    session_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.update_session(course_id, session_id, None, current_teacher, db, remove=True)


@journal_router.get('/sessions/{session_id}/attendance', response_model=AttendancePage)
async def get_attendance(
    course_id: int,
    session_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
):
    return await journal_service.attendance_report(course_id, session_id, current_teacher, db, page, page_size)


@journal_router.put('/sessions/{session_id}/attendance', response_model=AttendanceResult)
async def mark_attendance(
    course_id: int,
    session_id: int,
    data: AttendanceBulk,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.mark_attendance(course_id, session_id, data, current_teacher, db)


@journal_router.delete('/sessions/{session_id}/attendance/{student_id}', response_model=MessageResponse)
async def clear_attendance(
    course_id: int,
    session_id: int,
    student_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.clear_attendance(course_id, session_id, student_id, current_teacher, db)


@journal_router.get('/grades', response_model=JournalPage[GradeResponse])
async def list_grades(
    course_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    student_id: int | None = Query(None, gt=0),
    session_id: int | None = Query(None, gt=0),
):
    return await journal_service.list_grades(course_id, current_teacher, db, page, page_size, student_id, session_id)


@journal_router.post('/grades', response_model=GradeResponse, status_code=201)
async def create_grade(
    course_id: int,
    data: GradeCreate,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.create_grade(course_id, data, current_teacher, db)


@journal_router.patch('/grades/{grade_id}', response_model=GradeResponse)
async def update_grade(
    course_id: int,
    grade_id: int,
    data: GradeUpdate,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.update_grade(course_id, grade_id, data, current_teacher, db)


@journal_router.delete('/grades/{grade_id}', response_model=GradeResponse)
async def delete_grade(
    course_id: int,
    grade_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    return await journal_service.update_grade(course_id, grade_id, None, current_teacher, db, remove=True)


@journal_router.get('/history', response_model=JournalPage[HistoryResponse])
async def history(
    course_id: int,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    entity_type: Literal['session', 'attendance', 'grade'] | None = None,
    record_id: int | None = Query(None, gt=0),
):
    return await journal_service.list_history(course_id, current_teacher, db, page, page_size, entity_type, record_id)


@journal_router.get('/export')
async def export(
    course_id: int,
    kind: Literal['sessions', 'attendance', 'grades'],
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db),
):
    content = await journal_service.export_csv(course_id, kind, current_teacher, db)
    return Response(content, media_type='text/csv', headers={
        'Content-Disposition': f'attachment; filename="journal-{course_id}-{kind}.csv"', 'Cache-Control': 'no-store'})

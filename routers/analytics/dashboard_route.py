from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_admin, get_current_teacher, get_current_user
from models import User
from schemas.analytics.dashboard import Bucket, OrganizationDashboard, StudentDashboard, TeacherDashboard
from service import analytics_service

router = APIRouter(prefix='/dashboards', tags=['Дашборды'])
Database = Annotated[AsyncSession, Depends(get_db)]
CourseFilter = Annotated[int | None, Query(gt=0, le=2147483647)]


@router.get('/teacher', response_model=TeacherDashboard, summary='Сводка по курсам преподавателя')
async def teacher_dashboard(
    db: Database, user: Annotated[User, Depends(get_current_teacher)],
    course_id: CourseFilter = None, bucket: Bucket = 'day'
):
    return await analytics_service.teacher_dashboard(db, user, course_id, bucket)


@router.get('/student', response_model=StudentDashboard, summary='Личная успеваемость и учебные задачи')
async def student_dashboard(
    db: Database, user: Annotated[User, Depends(get_current_user)],
    course_id: CourseFilter = None, bucket: Bucket = 'day'
):
    return await analytics_service.student_dashboard(db, user, course_id, bucket)


@router.get('/organization', response_model=OrganizationDashboard, summary='Статистика текущей организации')
async def organization_dashboard(db: Database, user: Annotated[User, Depends(get_current_admin)]):
    return await analytics_service.organization_dashboard(db, user)

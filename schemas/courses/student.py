from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from schemas.courses.course import CourseResponse, MaterialFileInfo, ModuleResponse
from schemas.users.user import UserResponse
from models.common import ApplicationStatus, MaterialType
from schemas.common.brief import TestBriefInfo
from schemas.common.base import ORMModel, PaginationMeta

# COURSE APPLICATION (ЗАЯВКИ)


class CourseApplicationCreate(BaseModel):
    pass


class CourseApplicationResponse(ORMModel):
    id: int
    course: CourseResponse
    user: UserResponse
    status: ApplicationStatus
    applied_at: datetime
    reviewed_at: Optional[datetime]
    reviewer: Optional[UserResponse] = None


class PaginatedApplicationsResponse(PaginationMeta):
    applications: List[CourseApplicationResponse]


class CourseApplicationDetailResponse(ORMModel):
    id: int
    user: UserResponse
    course: CourseResponse
    status: ApplicationStatus
    applied_at: datetime
    reviewed_at: Optional[datetime]
    reviewer: Optional[UserResponse] = None


# COURSE CATALOG (КАТАЛОГ КУРСОВ)


class CourseCardResponse(ORMModel):
    id: int
    title: str
    description: Optional[str]
    img_url: Optional[str]
    creator: Optional[UserResponse] = None
    created_at: datetime
    is_enrolled: bool = False
    application_status: Optional[ApplicationStatus] = None


class PaginatedCoursesResponse(PaginationMeta):
    courses: List[CourseCardResponse]


# STUDENT PROGRESS (ПРОГРЕСС)


class LessonProgressResponse(ORMModel):
    id: int
    lesson_id: int
    completed_at: datetime


class CourseProgressResponse(ORMModel):
    id: int
    course_id: int
    user_id: int
    completed_items: int
    total_items: int
    progress_percentage: float
    last_accessed_at: datetime


# ENROLLED COURSE (МОИ КУРСЫ)


class EnrolledCourseResponse(ORMModel):
    id: int
    title: str
    description: Optional[str]
    img_url: Optional[str]
    progress: Optional[CourseProgressResponse] = None
    application_status: Optional[ApplicationStatus] = None


class MyCoursesResponse(BaseModel):
    courses: List[EnrolledCourseResponse]


class StudentCourseProgressItem(BaseModel):
    id: int
    title: str
    description: Optional[str]
    img_url: Optional[str]
    created_at: datetime
    completed_lessons: int = 0
    completed_tests: int = 0
    completed_homework: int = 0
    total_lessons: int = 0
    total_tests: int = 0
    total_homework: int = 0
    progress_percentage: float = 0.0


class MyCoursesProgressResponse(PaginationMeta):
    courses: List[StudentCourseProgressItem]


# MODULE WITH PROGRESS (МОДУЛЬ С ПРОГРЕССОМ)


class MaterialProgressInfo(BaseModel):
    id: int
    title: str
    type: str
    position: int
    is_completed: bool
    completed_at: Optional[datetime] = None
    is_locked: bool = Field(
        default=False, description="Заблокирован ли доступ к материалу"
    )
    lock_reason: Optional[str] = Field(None, description="Причина блокировки")
    has_tests: bool = Field(default=False, description="Есть ли тесты у материала")
    has_homework: bool = Field(
        default=False, description="Есть ли домашняя работа у материала"
    )


class ModuleWithProgressResponse(BaseModel):
    id: int
    title: str
    position: int
    course_id: int
    materials: Optional[List[MaterialProgressInfo]] = []
    progress_percentage: float = 0.0
    completed_materials: int = 0
    total_materials: int = 0


class CourseModulesWithProgressResponse(BaseModel):
    course_id: int
    modules: List[ModuleWithProgressResponse] = []
    overall_progress: float = 0.0


class EnrolledCourseDetailResponse(BaseModel):
    id: int
    title: str
    description: Optional[str]
    img_url: Optional[str]
    creator: Optional[UserResponse] = None
    created_at: datetime
    overall_progress: float = 0.0
    completed_materials: int = 0
    total_materials: int = 0
    modules: List[ModuleWithProgressResponse] = []


class MaterialDetailForStudent(ORMModel):
    id: int
    module: ModuleResponse
    type: MaterialType
    title: str
    content_url: Optional[str]
    text_content: Optional[str]
    transcript: Optional[str]
    position: int
    files: List[MaterialFileInfo] = []
    has_tests: bool = False
    has_homework: bool = False
    tests: List[TestBriefInfo] = []
    is_completed: bool = False
    completed_at: Optional[datetime] = None


# PUBLIC
class PublicCourseCard(ORMModel):
    id: int
    title: str
    description: Optional[str]
    img_url: Optional[str]
    creator: Optional[UserResponse] = None
    created_at: datetime


class PaginatedPublicCoursesResponse(PaginatedCoursesResponse):
    courses: List[PublicCourseCard]


class EnrolledStudentResponse(ORMModel):
    user: UserResponse = Field(..., description="Студент")
    progress: Optional[CourseProgressResponse] = Field(
        None, description="Прогресс студента (если есть)"
    )


class EnrolledStudentsListResponse(PaginationMeta):
    page: int = 1
    page_size: int = 50
    total_pages: int = 0
    students: List[EnrolledStudentResponse] = []

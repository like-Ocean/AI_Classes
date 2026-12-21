from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from schemas.files.storage import StorageQuotaResponse
from schemas.subscriptions.subscription import FeaturesResponse

Bucket = Literal['day', 'week', 'month']


class CourseStats(BaseModel):
    course_id: int
    title: str
    enrolled: int
    finished: int
    completion_percent: float | None
    completed_materials: int
    assigned_materials: int
    progress_percent: float | None
    average_grade: float | None
    attendance_percent: float | None


class Performance(BaseModel):
    average_grade: float | None
    average_test_score: float | None


class Period(Performance):
    period: date
    active_students: int


class AcademicDashboard(Performance):
    courses: list[CourseStats]
    progress_percent: float | None
    marked_sessions: int
    attendance_percent: float | None
    bucket: Bucket
    timezone: str
    timeline: list[Period]


class Group(BaseModel):
    group_name: str | None
    students: int
    progress_percent: float | None
    average_grade: float | None
    attendance_percent: float | None


class Behind(BaseModel):
    course_id: int
    user_id: int
    full_name: str
    group_name: str
    progress_percent: float
    group_percent: float


class Work(BaseModel):
    course_id: int
    assignment_id: int
    material_id: int
    title: str
    user_id: int
    full_name: str
    submission_id: int | None
    deadline: datetime
    submitted_at: datetime | None


class Material(BaseModel):
    course_id: int
    material_id: int
    title: str


class Stop(Material):
    students: int


class GradeRange(BaseModel):
    low: int
    high: int
    count: int


class TeacherDashboard(AcademicDashboard):
    students: int
    groups: list[Group]
    behind_count: int
    behind: list[Behind]
    overdue_count: int
    overdue: list[Work]
    pending_count: int
    pending: list[Work]
    possible_stops: list[Stop]
    grade_distribution: list[GradeRange]


class Topic(Material):
    tests: int
    best_score_average: float
    level: Literal['strong', 'weak']


class Task(Material):
    entity_id: int
    kind: Literal['homework', 'test']
    due_at: datetime | None
    revision_required: bool
    exhausted: bool


class Session(BaseModel):
    course_id: int
    session_id: int
    topic: str
    starts_at: datetime
    timezone: str


class StudentDashboard(AcademicDashboard):
    deadlines: list[Task]
    debts: list[Task]
    upcoming_sessions: list[Session]
    topics: list[Topic]


class AIUsage(BaseModel):
    tests: int
    bank_generations: int
    feedback: int
    summaries: int
    summary_requests: int


class OrganizationDashboard(BaseModel):
    tenant_id: int
    students: int
    teachers: int
    courses: int
    published_courses: int
    popular_courses: list[CourseStats]
    completion_percent: float | None
    ai_usage: AIUsage
    plan: str
    effective_plan: str
    subscription_status: str
    features: FeaturesResponse
    storage: StorageQuotaResponse

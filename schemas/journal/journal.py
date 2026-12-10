from datetime import datetime
from typing import Generic, Literal, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from helpers.journal.time_helper import normalize_session_time

AttendanceStatus = Literal["present", "absent", "late"]


class JournalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionCreate(JournalInput):
    topic: str = Field(min_length=1, max_length=255, pattern=r"\S")
    starts_at: AwareDatetime
    timezone: str = Field(default="Asia/Yekaterinburg", max_length=64)

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Use a valid IANA timezone") from None
        return value

    @model_validator(mode="after")
    def valid_local_time(self):
        normalize_session_time(self.starts_at, self.timezone)
        self.topic = self.topic.strip()
        return self


class SessionUpdate(JournalInput):
    topic: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"\S")
    starts_at: AwareDatetime | None = None
    timezone: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def nonempty(self):
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Provide at least one non-null field")
        return self


class AttendanceEntry(JournalInput):
    student_id: int = Field(gt=0)
    status: AttendanceStatus


class AttendanceBulk(JournalInput):
    all_students_status: AttendanceStatus | None = None
    entries: list[AttendanceEntry] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def unique_students(self):
        if self.all_students_status is None and not self.entries:
            raise ValueError("Provide entries or all_students_status")
        if len({entry.student_id for entry in self.entries}) != len(self.entries):
            raise ValueError("Duplicate student_id in entries")
        return self


class GradeCreate(JournalInput):
    student_id: int = Field(gt=0)
    session_id: int | None = Field(default=None, gt=0)
    value: StrictInt = Field(ge=0, le=100)
    comment: str | None = Field(default=None, max_length=2000)


class GradeUpdate(JournalInput):
    session_id: int | None = Field(default=None, gt=0)
    value: StrictInt | None = Field(default=None, ge=0, le=100)
    comment: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def nonempty(self):
        if not self.model_fields_set or ("value" in self.model_fields_set and self.value is None):
            raise ValueError("Provide changes; value must not be null")
        return self


T = TypeVar('T')


class JournalPage(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


class SessionResponse(BaseModel):
    id: int
    course_id: int
    topic: str
    starts_at: AwareDatetime
    local_starts_at: AwareDatetime
    timezone: str
    created_by: int | None
    updated_by: int | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class StudentResponse(BaseModel):
    student_id: int
    student_name: str
    is_enrolled: bool


class AttendanceResponse(StudentResponse):
    status: AttendanceStatus | None
    attendance_id: int | None
    marked_by: int | None
    marked_at: datetime | None


class AttendancePage(JournalPage[AttendanceResponse]):
    session: SessionResponse


class AttendanceResult(BaseModel):
    session_id: int
    changed_count: int


class GradeResponse(BaseModel):
    id: int
    course_id: int
    student_id: int
    session_id: int | None
    value: int
    comment: str | None
    updated_by: int | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class HistoryResponse(BaseModel):
    id: int
    course_id: int
    entity_type: Literal['session', 'attendance', 'grade']
    record_id: int
    action: Literal['create', 'update', 'delete']
    actor_id: int | None
    changed_at: datetime
    before: dict | None
    after: dict | None

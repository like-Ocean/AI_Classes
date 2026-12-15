from models.tenants.columns import tenant_column
from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class JournalSession(Base):
    __tablename__ = "journal_sessions"
    tenant_id = tenant_column()
    __table_args__ = (
        UniqueConstraint("id", "course_id", name="uq_journal_session_course"),
        Index("ix_journal_sessions_course_starts", "course_id", "starts_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(String(255))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JournalAttendance(Base):
    __tablename__ = "journal_attendance"
    tenant_id = tenant_column()
    __table_args__ = (
        UniqueConstraint("session_id", "student_id", name="uq_journal_attendance_student"),
        CheckConstraint("status IN ('present', 'absent', 'late')", name="ck_journal_attendance_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("journal_sessions.id", ondelete="CASCADE"))
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    marked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    marked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JournalGrade(Base):
    __tablename__ = "journal_grades"
    tenant_id = tenant_column()
    __table_args__ = (
        CheckConstraint("value BETWEEN 0 AND 100", name="ck_journal_grade_value"),
        ForeignKeyConstraint(["session_id", "course_id"], ["journal_sessions.id", "journal_sessions.course_id"],
                             ondelete="CASCADE", name="fk_journal_grade_session_course"),
        Index("ix_journal_grades_course_student", "course_id", "student_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    session_id: Mapped[int | None] = mapped_column(Integer)
    value: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JournalHistory(Base):
    __tablename__ = "journal_history"
    tenant_id = tenant_column()
    __table_args__ = (
        CheckConstraint("entity_type IN ('session', 'attendance', 'grade')", name="ck_journal_history_entity"),
        CheckConstraint("action IN ('create', 'update', 'delete')", name="ck_journal_history_action"),
        Index("ix_journal_history_course_id", "course_id", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    entity_type: Mapped[str] = mapped_column(String(16))
    record_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)

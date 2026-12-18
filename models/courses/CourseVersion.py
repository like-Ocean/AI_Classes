from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base
from models.tenants.columns import tenant_column


class CourseVersion(Base):
    __tablename__ = 'course_versions'
    __table_args__ = (UniqueConstraint('course_id', 'number', name='uq_course_version_number'),)
    tenant_id = tenant_column()
    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey('courses.id', ondelete='RESTRICT'), index=True)
    number: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict] = mapped_column(JSONB)
    message: Mapped[str] = mapped_column(String(500), default='')
    published_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))
    restored_from: Mapped[int | None] = mapped_column(ForeignKey('course_versions.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CourseDraft(Base):
    __tablename__ = 'course_drafts'
    tenant_id = tenant_column()
    course_id: Mapped[int] = mapped_column(ForeignKey('courses.id', ondelete='CASCADE'), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    content: Mapped[dict] = mapped_column(JSONB)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))


class CourseVersionFile(Base):
    __tablename__ = 'course_version_files'
    tenant_id = tenant_column()
    version_id: Mapped[int] = mapped_column(ForeignKey('course_versions.id', ondelete='CASCADE'), primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey('files.id', ondelete='RESTRICT'), primary_key=True)


class CourseDraftFile(Base):
    __tablename__ = 'course_draft_files'
    tenant_id = tenant_column()
    course_id: Mapped[int] = mapped_column(ForeignKey('course_drafts.course_id', ondelete='CASCADE'), primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey('files.id', ondelete='RESTRICT'), primary_key=True)

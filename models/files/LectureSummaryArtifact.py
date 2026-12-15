from models.tenants.columns import tenant_column
from datetime import datetime
from uuid import UUID
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class LectureSummaryArtifact(Base):
    __tablename__ = 'lecture_summary_artifacts'
    tenant_id = tenant_column()
    __table_args__ = (
        UniqueConstraint('transcription_id', 'transcription_sha256', 'profile', name='uq_summary_transcription_profile'),
        CheckConstraint('size_bytes > 0 AND chapter_count > 0 AND request_count >= 0', name='ck_summary_output'),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey('files.id', ondelete='CASCADE'))
    transcription_id: Mapped[UUID] = mapped_column(ForeignKey('transcription_artifacts.id', ondelete='CASCADE'))
    transcription_sha256: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[UUID] = mapped_column(ForeignKey('jobs.id', ondelete='CASCADE'), unique=True)
    profile: Mapped[str] = mapped_column(String(64))
    relative_path: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    chapter_count: Mapped[int] = mapped_column(Integer)
    request_count: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

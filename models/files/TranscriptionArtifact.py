from models.tenants.columns import tenant_column
from datetime import datetime
from uuid import UUID
from sqlalchemy import BigInteger, CheckConstraint, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class TranscriptionArtifact(Base):
    __tablename__ = 'transcription_artifacts'
    tenant_id = tenant_column()
    __table_args__ = (
        UniqueConstraint('source_file_id', 'source_hash', 'source_size', 'profile', name='uq_transcription_source_profile'),
        CheckConstraint('size_bytes > 0 AND segment_count >= 0 AND duration_seconds >= 0', name='ck_transcription_output'),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey('files.id', ondelete='CASCADE'))
    job_id: Mapped[UUID] = mapped_column(ForeignKey('jobs.id', ondelete='CASCADE'), unique=True)
    source_hash: Mapped[str] = mapped_column(String(64))
    source_size: Mapped[int] = mapped_column(BigInteger)
    profile: Mapped[str] = mapped_column(String(64))
    relative_path: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    segment_count: Mapped[int] = mapped_column(Integer)
    duration_seconds: Mapped[float] = mapped_column(Float)
    language: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

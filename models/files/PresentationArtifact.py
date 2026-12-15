from models.tenants.columns import tenant_column
from datetime import datetime
from uuid import UUID
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class PresentationArtifact(Base):
    __tablename__ = "presentation_artifacts"
    tenant_id = tenant_column()
    __table_args__ = (
        UniqueConstraint("source_file_id", "source_hash", "source_size", "converter_version", name="uq_presentation_source_version"),
        CheckConstraint("page_count > 0 AND size_bytes > 0", name="ck_presentation_output"),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    source_hash: Mapped[str] = mapped_column(String(64))
    source_size: Mapped[int] = mapped_column(BigInteger)
    converter_version: Mapped[str] = mapped_column(String(64))
    relative_path: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    page_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

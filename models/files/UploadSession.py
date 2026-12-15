from models.tenants.columns import tenant_column
from datetime import datetime
from uuid import UUID
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class UploadSession(Base):
    __tablename__ = 'upload_sessions'
    tenant_id = tenant_column()
    __table_args__ = (
        CheckConstraint("status IN ('uploading','uploaded','completed','failed','expired','cancelled')", name='ck_upload_status'),
        CheckConstraint('total_bytes >= 0 AND uploaded_bytes >= 0 AND uploaded_bytes <= total_bytes', name='ck_upload_offset'),
        CheckConstraint("status NOT IN ('uploaded','completed') OR uploaded_bytes = total_bytes", name='ck_upload_complete_offset'),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    target_filename: Mapped[str] = mapped_column(String(255), unique=True)
    expected_sha256: Mapped[str] = mapped_column(String(64))
    upload_metadata: Mapped[dict] = mapped_column(JSONB)
    total_bytes: Mapped[int] = mapped_column(BigInteger)
    uploaded_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))
    file_id: Mapped[int | None] = mapped_column(ForeignKey('files.id', ondelete='SET NULL'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    cleaned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

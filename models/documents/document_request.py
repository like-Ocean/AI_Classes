from models.tenants.columns import tenant_column
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class DocumentRequest(Base):
    __tablename__ = "document_requests"
    tenant_id = tenant_column()

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    template_pdf: Mapped[bytes] = mapped_column(deferred=True)


class DocumentRecipient(Base):
    __tablename__ = "document_recipients"
    tenant_id = tenant_column()
    __table_args__ = (
        Index("ix_document_recipient_student_request", "student_id", "request_id"),
    )

    request_id: Mapped[int] = mapped_column(
        ForeignKey("document_requests.id", ondelete="CASCADE"), primary_key=True
    )
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    group_name: Mapped[str | None] = mapped_column(String(100))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_pdf: Mapped[bytes | None] = mapped_column(deferred=True)

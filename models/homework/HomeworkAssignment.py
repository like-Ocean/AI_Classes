from models.tenants.columns import tenant_column
from datetime import datetime
from typing import TYPE_CHECKING, List
from sqlalchemy import Boolean, Integer, Text, DateTime, ForeignKey, JSON, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from core.database import Base


if TYPE_CHECKING:
    from models import HomeworkSubmission, Material


class HomeworkAssignment(Base):
    __tablename__ = "homework_assignments"
    tenant_id = tenant_column()
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    module_id: Mapped[int] = mapped_column(
        ForeignKey("modules.id", ondelete="CASCADE"), nullable=False, index=True
    )
    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE"), nullable=False, index=True
    )
    material: Mapped["Material"] = relationship(
        "Material", back_populates="homework_assignments"
    )
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    allowed_formats: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    code_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("NOW()"), nullable=False
    )

    submissions: Mapped[List["HomeworkSubmission"]] = relationship(
        "HomeworkSubmission", back_populates="assignment", cascade="all, delete-orphan"
    )

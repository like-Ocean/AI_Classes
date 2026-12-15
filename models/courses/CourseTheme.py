from models.tenants.columns import tenant_column
from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class CourseTheme(Base):
    __tablename__ = "course_themes"
    tenant_id = tenant_column()
    __table_args__ = (CheckConstraint("schema_version >= 1", name="ck_course_themes_schema_version"),)

    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    palette: Mapped[dict] = mapped_column(JSONB, nullable=False)
    logo_file_id: Mapped[int | None] = mapped_column(ForeignKey("files.id", ondelete="SET NULL"), nullable=True)
    logo_media_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

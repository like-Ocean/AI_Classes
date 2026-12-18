from models.tenants.columns import tenant_column
from datetime import datetime
from typing import Optional, List
from sqlalchemy import String, Integer, ForeignKey, Text, TIMESTAMP, text, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from core.database import Base


class Course(Base):
    __tablename__ = "courses"
    tenant_id = tenant_column()

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    versioned: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    published_number: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    img_url: Mapped[Optional[str]] = mapped_column(String(500))  # переделать
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=text("NOW()"))

    creator_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    creator: Mapped[Optional["User"]] = relationship(
        "User",
        foreign_keys=[creator_id],
        back_populates="created_courses"
    )
    modules: Mapped[List["Module"]] = relationship(
        "Module", back_populates="course", cascade="all, delete-orphan"
    )
    editors: Mapped[List["CourseEditor"]] = relationship(
        "CourseEditor", back_populates="course", cascade="all, delete-orphan"
    )
    applications: Mapped[List["CourseApplication"]] = relationship(
        "CourseApplication", back_populates="course", cascade="all, delete-orphan"
    )
    enrollments: Mapped[List["CourseEnrollment"]] = relationship(
        "CourseEnrollment", back_populates="course", cascade="all, delete-orphan"
    )
    progress: Mapped[List["CourseProgress"]] = relationship(
        "CourseProgress",
        back_populates="course",
        cascade="all, delete-orphan"
    )
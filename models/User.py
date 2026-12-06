import datetime
from uuid import uuid4
from typing import TYPE_CHECKING, List
from sqlalchemy import String, DateTime, ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, Mapped, mapped_column
from core.database import Base


if TYPE_CHECKING:
    from models import (
        Comment,
        CommentReaction,
        Course,
        CourseApplication,
        CourseEditor,
        CourseEnrollment,
        CourseProgress,
        HomeworkAssignment,
        HomeworkSubmission,
        LessonProgress,
        RefreshToken,
        Role,
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    uuid: Mapped[uuid4] = mapped_column(UUID(as_uuid=True), default=uuid4, unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    patronymic: Mapped[str | None] = mapped_column(String(100))
    group_name: Mapped[str | None] = mapped_column(String(100))

    document_group_name: Mapped[str | None] = mapped_column(String(100), index=True)

    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False)
    role: Mapped["Role"] = relationship("Role", back_populates="users")

    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        "RefreshToken",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    created_courses: Mapped[List["Course"]] = relationship(
        "Course",
        back_populates="creator",
        foreign_keys="Course.creator_id",
        cascade="all, delete-orphan"
    )
    applications: Mapped[List["CourseApplication"]] = relationship(
        "CourseApplication",
        back_populates="user",
        foreign_keys="CourseApplication.user_id",
        cascade="all, delete-orphan"
    )
    enrollments: Mapped[List["CourseEnrollment"]] = relationship(
        "CourseEnrollment",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    editable_courses: Mapped[List["CourseEditor"]] = relationship(
        "CourseEditor",
        back_populates="user",
        foreign_keys="CourseEditor.user_id",
        cascade="all, delete-orphan"
    )
    lesson_progress: Mapped[List["LessonProgress"]] = relationship(
        "LessonProgress",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    course_progress: Mapped[List["CourseProgress"]] = relationship(
        "CourseProgress",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    comments: Mapped[List["Comment"]] = relationship(
        "Comment",
        back_populates="author",
        cascade="all, delete-orphan"
    )
    comment_reactions: Mapped[List["CommentReaction"]] = relationship(
        "CommentReaction",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    homework_assignments_created: Mapped[List["HomeworkAssignment"]] = relationship(
        "HomeworkAssignment",
        foreign_keys="HomeworkAssignment.created_by"
    )
    homework_submissions: Mapped[List["HomeworkSubmission"]] = relationship(
        "HomeworkSubmission",
        back_populates="student",
        foreign_keys="HomeworkSubmission.student_id",
        cascade="all, delete-orphan"
    )

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("NOW()"), nullable=False)

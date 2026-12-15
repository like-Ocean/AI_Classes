from models.tenants.columns import tenant_column
from datetime import datetime
from typing import Optional
from sqlalchemy import Integer, String, Text, ForeignKey, DateTime, Enum as SAEnum, text, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from core.database import Base
from models.common import PostAudience


class Post(Base):
    __tablename__ = "posts"
    tenant_id = tenant_column()
    __table_args__ = (
        CheckConstraint(
            "(audience_type = 'global' AND course_id IS NULL) OR "
            "(audience_type = 'course' AND course_id IS NOT NULL)",
            name="ck_posts_audience_course",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    audience_type: Mapped[PostAudience] = mapped_column(
        SAEnum(PostAudience, name="post_audience", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    course_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), nullable=True, index=True
    )
    author_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False)

    author: Mapped[Optional["User"]] = relationship("User", foreign_keys=[author_id])
    course: Mapped[Optional["Course"]] = relationship("Course", foreign_keys=[course_id])

from models.tenants.columns import tenant_column
from typing import List, Optional
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import Integer, ForeignKey, Boolean, TIMESTAMP, text, Index
from sqlalchemy.dialects.postgresql import JSONB
from core.database import Base


class TestAttempt(Base):
    __tablename__ = "test_attempts"
    tenant_id = tenant_column()
    variant: Mapped[dict | None] = mapped_column(JSONB)
    deadline_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    __table_args__ = (
        Index("idx_user_test_attempt", "user_id", "test_id"),
        Index(
            "uq_test_attempt_active_user_test",
            "user_id",
            "test_id",
            unique=True,
            postgresql_where=text("finished_at IS NULL")
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="RESTRICT"), nullable=False, index=True)
    score: Mapped[Optional[int]] = mapped_column(Integer)
    passed: Mapped[Optional[bool]] = mapped_column(Boolean)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=text("NOW()"), nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True))
    blocked_until: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True))
    current_question_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL")
    )

    question_attempts: Mapped[List["QuestionAttempt"]] = relationship(
        "QuestionAttempt",
        back_populates="test_attempt",
        cascade="all, delete-orphan"
    )
    test: Mapped["Test"] = relationship("Test", back_populates="attempts")
    user: Mapped["User"] = relationship("User")
    current_question: Mapped[Optional["Question"]] = relationship("Question")
    feedback: Mapped["TestAttemptFeedback"] = relationship(
        "TestAttemptFeedback",
        back_populates="test_attempt",
        cascade="all, delete-orphan"
    )


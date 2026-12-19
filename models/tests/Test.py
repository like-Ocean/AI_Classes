from models.tenants.columns import tenant_column
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import Integer, String, ForeignKey, Boolean, text
from sqlalchemy.dialects.postgresql import JSONB
from core.database import Base


if TYPE_CHECKING:
    from ..comments import Comment
    from ..courses import Material
    from .Question import Question
    from .TestAttempt import TestAttempt


class Test(Base):
    __tablename__ = "tests"
    tenant_id = tenant_column()
    rules: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    num_questions: Mapped[int] = mapped_column(Integer, nullable=False)
    time_limit_seconds: Mapped[Optional[int]] = mapped_column(Integer)
    pass_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default=text("'draft'"), nullable=False)
    generated_by_nn: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    module_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("modules.id", ondelete="CASCADE"), nullable=True
    )
    material_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("materials.id", ondelete="SET NULL"),
        nullable=True, index=True
    )

    material: Mapped[Optional["Material"]] = relationship(
        "Material",
        back_populates="tests"
    )

    questions: Mapped[List["Question"]] = relationship(
        "Question",
        back_populates="test",
        order_by="(Question.position, Question.id)",
        cascade="all, delete-orphan"
    )
    attempts: Mapped[List["TestAttempt"]] = relationship(
        "TestAttempt",
        back_populates="test",
        passive_deletes="all"
    )
    comments: Mapped[List["Comment"]] = relationship(
        "Comment",
        back_populates="test",
        cascade="all, delete-orphan"
    )

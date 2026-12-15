from models.tenants.columns import tenant_column
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import Integer, Text, ForeignKey
from sqlalchemy import Enum as SAEnum
from core.database import Base
from ..common import QuestionType


if TYPE_CHECKING:
    from .AnswerOption import AnswerOption
    from .Test import Test


class Question(Base):
    __tablename__ = "questions"
    tenant_id = tenant_column()

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[QuestionType] = mapped_column(SAEnum(QuestionType, name="question_type"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    hint_text: Mapped[Optional[str]] = mapped_column(Text)
    correct_answers: Mapped[Optional[dict]] = mapped_column(JSONB)

    test: Mapped["Test"] = relationship("Test", back_populates="questions")
    options: Mapped[List["AnswerOption"]] = relationship(
        "AnswerOption",
        back_populates="question",
        order_by="AnswerOption.id",
        cascade="all, delete-orphan"
    )

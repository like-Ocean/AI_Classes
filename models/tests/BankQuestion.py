from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base
from models.tenants.columns import tenant_column


class BankQuestion(Base):
    __tablename__ = 'bank_questions'
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id = tenant_column()
    course_id: Mapped[int] = mapped_column(ForeignKey('courses.id', ondelete='CASCADE'), index=True)
    category: Mapped[str] = mapped_column(String(100))
    difficulty: Mapped[str] = mapped_column(String(10))
    content: Mapped[dict] = mapped_column(JSONB)
    generated_by_nn: Mapped[bool]

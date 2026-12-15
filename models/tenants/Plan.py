from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class Plan(Base):
    __tablename__ = 'plans'
    name: Mapped[str] = mapped_column(String(16), primary_key=True)
    lecture_summaries: Mapped[bool]

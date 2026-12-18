from sqlalchemy import BigInteger, Boolean, String, text
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class Plan(Base):
    __tablename__ = 'plans'
    name: Mapped[str] = mapped_column(String(16), primary_key=True)
    lecture_summaries: Mapped[bool]
    theme_versions: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    storage_limit_bytes: Mapped[int] = mapped_column(BigInteger, server_default=text('5368709120'))

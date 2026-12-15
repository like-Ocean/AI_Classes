from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class Tenant(Base):
    __tablename__ = 'tenants'
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    plan: Mapped[str] = mapped_column(ForeignKey('plans.name'), server_default='Default')

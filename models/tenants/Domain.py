from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class Domain(Base):
    __tablename__ = 'domains'
    hostname: Mapped[str] = mapped_column(String(253), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey('tenants.id'), index=True)

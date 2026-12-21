from datetime import date, datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class MaterialVisit(Base):
    __tablename__ = 'material_visits'
    tenant_id: Mapped[int] = mapped_column(ForeignKey('tenants.id'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    material_id: Mapped[int] = mapped_column(ForeignKey('materials.id', ondelete='CASCADE'), primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    last_visit: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AIGeneration(Base):
    __tablename__ = 'ai_generations'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey('tenants.id'))
    kind: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class Subscription(Base):
    __tablename__ = 'subscriptions'
    __table_args__ = (
        CheckConstraint("status IN ('active','suspended')", name='ck_subscription_status'),
        CheckConstraint('ends_at IS NULL OR ends_at > starts_at', name='ck_subscription_period'),
        CheckConstraint('revision >= 1', name='ck_subscription_revision'),
    )
    tenant_id: Mapped[int] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), server_default='active')
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, server_default=text('1'))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

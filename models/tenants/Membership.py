from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class Membership(Base):
    __tablename__ = 'tenant_memberships'
    tenant_id: Mapped[int] = mapped_column(ForeignKey('tenants.id'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey('roles.id'))

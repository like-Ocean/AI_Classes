from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class MaterialDocument(Base):
    __tablename__ = 'material_documents'

    material_id: Mapped[int] = mapped_column(ForeignKey('materials.id', ondelete='CASCADE'), primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey('files.id', ondelete='CASCADE'), primary_key=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey('tenants.id'))

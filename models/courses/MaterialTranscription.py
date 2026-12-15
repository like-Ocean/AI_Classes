from models.tenants.columns import tenant_column
from datetime import datetime
from uuid import UUID
from sqlalchemy import DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


class MaterialTranscription(Base):
    __tablename__ = 'material_transcriptions'
    tenant_id = tenant_column()
    __table_args__ = (UniqueConstraint('material_id', 'file_id', name='uq_material_transcription_file'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    material_id: Mapped[int] = mapped_column(ForeignKey('materials.id', ondelete='CASCADE'))
    file_id: Mapped[int] = mapped_column(ForeignKey('files.id', ondelete='CASCADE'))
    # NULL marks legacy text that existed before asynchronous transcription.
    artifact_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), ForeignKey('transcription_artifacts.id', ondelete='SET NULL'))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

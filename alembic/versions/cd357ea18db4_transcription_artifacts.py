"""Cached transcription metadata and per-material application markers."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = 'cd357ea18db4'
down_revision = 'bc246d907ca3'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('transcription_artifacts',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('source_file_id', sa.Integer(), sa.ForeignKey('files.id', ondelete='CASCADE'), nullable=False),
        sa.Column('job_id', UUID(as_uuid=True), sa.ForeignKey('jobs.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('source_hash', sa.String(64), nullable=False),
        sa.Column('source_size', sa.BigInteger(), nullable=False),
        sa.Column('profile', sa.String(64), nullable=False),
        sa.Column('relative_path', sa.String(255), nullable=False),
        sa.Column('sha256', sa.String(64), nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('segment_count', sa.Integer(), nullable=False),
        sa.Column('duration_seconds', sa.Float(), nullable=False),
        sa.Column('language', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('source_file_id', 'source_hash', 'source_size', 'profile', name='uq_transcription_source_profile'),
        sa.CheckConstraint('size_bytes > 0 AND segment_count >= 0 AND duration_seconds >= 0', name='ck_transcription_output'),
    )
    op.create_table('material_transcriptions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('material_id', sa.Integer(), sa.ForeignKey('materials.id', ondelete='CASCADE'), nullable=False),
        sa.Column('file_id', sa.Integer(), sa.ForeignKey('files.id', ondelete='CASCADE'), nullable=False),
        sa.Column('artifact_id', UUID(as_uuid=True), sa.ForeignKey('transcription_artifacts.id', ondelete='SET NULL')),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('material_id', 'file_id', name='uq_material_transcription_file'),
    )
    # Preserve manually edited / already generated legacy transcripts on first processing.
    op.execute("""INSERT INTO material_transcriptions (material_id, file_id)
        SELECT DISTINCT mf.material_id, mf.file_id FROM material_files mf
        JOIN materials m ON m.id = mf.material_id JOIN files f ON f.id = mf.file_id
        WHERE m.transcript IS NOT NULL AND btrim(m.transcript) <> ''
        AND lower(f.original_filename) ~ '\\.(mp4|webm|avi|mov|mp3|wav)$'
        ON CONFLICT (material_id, file_id) DO NOTHING""")


def downgrade():
    op.drop_table('material_transcriptions')
    op.drop_table('transcription_artifacts')

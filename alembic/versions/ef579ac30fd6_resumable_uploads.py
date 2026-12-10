"""Persistent upload sessions, separate from registered files and processing jobs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = 'ef579ac30fd6'
down_revision = 'de468fb29ec5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('upload_sessions',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('original_filename', sa.String(255), nullable=False),
        sa.Column('mime_type', sa.String(100), nullable=False),
        sa.Column('target_filename', sa.String(255), nullable=False, unique=True),
        sa.Column('expected_sha256', sa.String(64), nullable=False),
        sa.Column('upload_metadata', JSONB(), nullable=False),
        sa.Column('total_bytes', sa.BigInteger(), nullable=False),
        sa.Column('uploaded_bytes', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('error_code', sa.String(64)),
        sa.Column('file_id', sa.Integer(), sa.ForeignKey('files.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('uploading','uploaded','completed','failed','expired','cancelled')", name='ck_upload_status'),
        sa.CheckConstraint('total_bytes >= 0 AND uploaded_bytes >= 0 AND uploaded_bytes <= total_bytes', name='ck_upload_offset'),
        sa.CheckConstraint("status NOT IN ('uploaded','completed') OR uploaded_bytes = total_bytes", name='ck_upload_complete_offset'),
    )
    op.create_index('ix_upload_sessions_created_by', 'upload_sessions', ['created_by'])
    op.create_index('ix_upload_sessions_expires_at', 'upload_sessions', ['expires_at'])


def downgrade():
    op.drop_table('upload_sessions')

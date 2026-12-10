"""Private lecture summary artifact metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = 'de468fb29ec5'
down_revision = 'cd357ea18db4'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('lecture_summary_artifacts',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('source_file_id', sa.Integer(), sa.ForeignKey('files.id', ondelete='CASCADE'), nullable=False),
        sa.Column('transcription_id', UUID(as_uuid=True), sa.ForeignKey('transcription_artifacts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('transcription_sha256', sa.String(64), nullable=False),
        sa.Column('job_id', UUID(as_uuid=True), sa.ForeignKey('jobs.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('profile', sa.String(64), nullable=False),
        sa.Column('relative_path', sa.String(255), nullable=False),
        sa.Column('sha256', sa.String(64), nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('chapter_count', sa.Integer(), nullable=False),
        sa.Column('request_count', sa.Integer(), nullable=False),
        sa.Column('provider', sa.String(16), nullable=False),
        sa.Column('model', sa.String(255), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('transcription_id', 'transcription_sha256', 'profile', name='uq_summary_transcription_profile'),
        sa.CheckConstraint('size_bytes > 0 AND chapter_count > 0 AND request_count >= 0', name='ck_summary_output'),
    )


def downgrade():
    op.drop_table('lecture_summary_artifacts')

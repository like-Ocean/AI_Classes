"""Persistent jobs, execution attempts and worker heartbeats."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = 'ab135c8f6b92'
down_revision = 'fa024b7e5a81'
branch_labels = None
depends_on = None


def timestamp(name, nullable=True, default=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, server_default=sa.func.now() if default else None)


def upgrade():
    op.create_table('jobs',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('type', sa.String(64), nullable=False),
        sa.Column('payload', JSONB(), nullable=False),
        sa.Column('idempotency_key', sa.String(255), nullable=False, unique=True),
        sa.Column('file_id', sa.Integer(), sa.ForeignKey('files.id', ondelete='SET NULL')),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('status', sa.String(16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('max_attempts', sa.Integer(), nullable=False, server_default=sa.text('3')),
        timestamp('available_at', False, True), timestamp('created_at', False, True), timestamp('updated_at', False, True),
        timestamp('started_at'), timestamp('finished_at'), sa.Column('lease_token', UUID(as_uuid=True)),
        timestamp('lease_expires_at'), timestamp('heartbeat_at'), sa.Column('error_code', sa.String(64)),
        sa.Column('error', sa.String(512)), sa.Column('result', JSONB(none_as_null=True)),
        sa.CheckConstraint("status IN ('pending', 'processing', 'done', 'failed')", name='ck_jobs_status'),
        sa.CheckConstraint('attempts >= 0 AND max_attempts >= 1 AND attempts <= max_attempts', name='ck_jobs_attempts'),
        sa.CheckConstraint("(status = 'processing' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL) OR "
                           "(status != 'processing' AND lease_token IS NULL AND lease_expires_at IS NULL)", name='ck_jobs_lease'),
        sa.CheckConstraint("(status IN ('done', 'failed')) = (finished_at IS NOT NULL)", name='ck_jobs_finished'),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'", name='ck_jobs_payload'))
    op.create_index('ix_jobs_pending', 'jobs', ['available_at', 'created_at'], postgresql_where=sa.text("status = 'pending'"))
    op.create_index('ix_jobs_processing_lease', 'jobs', ['lease_expires_at'], postgresql_where=sa.text("status = 'processing'"))
    op.create_table('job_attempts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('job_id', UUID(as_uuid=True), sa.ForeignKey('jobs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False), sa.Column('worker_id', sa.String(128), nullable=False),
        sa.Column('status', sa.String(16), nullable=False), timestamp('started_at', False), timestamp('finished_at'),
        sa.Column('duration_ms', sa.Float()), sa.Column('error_code', sa.String(64)),
        sa.UniqueConstraint('job_id', 'number', name='uq_job_attempt_number'),
        sa.CheckConstraint("status IN ('processing', 'done', 'failed')", name='ck_job_attempt_status'))
    op.create_index('ix_job_attempts_finished', 'job_attempts', ['finished_at'])
    op.create_table('worker_heartbeats',
        sa.Column('id', sa.String(128), primary_key=True), sa.Column('concurrency', sa.Integer(), nullable=False),
        sa.Column('is_running', sa.Boolean(), nullable=False), timestamp('started_at', False), timestamp('last_seen_at', False),
        sa.CheckConstraint('concurrency BETWEEN 1 AND 8', name='ck_worker_concurrency'))


def downgrade():
    op.drop_table('worker_heartbeats')
    op.drop_table('job_attempts')
    op.drop_table('jobs')

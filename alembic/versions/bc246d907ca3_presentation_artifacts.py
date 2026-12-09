"""Versioned, private presentation PDF artifacts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "bc246d907ca3"
down_revision = "ab135c8f6b92"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "presentation_artifacts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("source_file_id", sa.Integer(), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", UUID(as_uuid=True), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("source_size", sa.BigInteger(), nullable=False),
        sa.Column("converter_version", sa.String(64), nullable=False),
        sa.Column("relative_path", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source_file_id", "source_hash", "source_size", "converter_version", name="uq_presentation_source_version"),
        sa.CheckConstraint("page_count > 0 AND size_bytes > 0", name="ck_presentation_output"),
    )


def downgrade():
    op.drop_table("presentation_artifacts")

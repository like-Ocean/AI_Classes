"""Collect private student documents."""

import sqlalchemy as sa

from alembic import op

revision = "e5c917d438ab"
down_revision = "95cf570de696"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "document_requests",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column(
            "created_by", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("template_pdf", sa.LargeBinary, nullable=False),
    )
    op.create_table(
        "document_recipients",
        sa.Column(
            "request_id",
            sa.Integer,
            sa.ForeignKey("document_requests.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "student_id",
            sa.Integer,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("group_name", sa.String(100)),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("response_pdf", sa.LargeBinary),
    )
    op.create_index(
        "ix_document_recipient_student_request",
        "document_recipients",
        ["student_id", "request_id"],
    )


def downgrade():
    op.drop_table("document_recipients")
    op.drop_table("document_requests")

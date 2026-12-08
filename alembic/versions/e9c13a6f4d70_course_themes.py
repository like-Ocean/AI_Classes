"""Add course-scoped themes, palette schema and managed logos."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e9c13a6f4d70"
down_revision = "d8b02f5e3c69"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "course_themes",
        sa.Column("course_id", sa.Integer(), sa.ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("palette", postgresql.JSONB(), nullable=False),
        sa.Column("logo_file_id", sa.Integer(), sa.ForeignKey("files.id", ondelete="SET NULL")),
        sa.Column("logo_media_type", sa.String(50)),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("schema_version >= 1", name="ck_course_themes_schema_version"),
    )


def downgrade():
    op.drop_table("course_themes")

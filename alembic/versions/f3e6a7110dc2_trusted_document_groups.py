"""Store the document group explicitly assigned by an administrator."""

from alembic import op
import sqlalchemy as sa

revision = "f3e6a7110dc2"
down_revision = "e5c917d438ab"
branch_labels = None
depends_on = None


def upgrade():
    # Profile groups are self-reported, so existing users start unassigned.
    op.add_column("users", sa.Column("document_group_name", sa.String(100)))
    op.create_index("ix_users_document_group_name", "users", ["document_group_name"])


def downgrade():
    op.drop_index("ix_users_document_group_name", table_name="users")
    op.drop_column("users", "document_group_name")

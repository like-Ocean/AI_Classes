"""Track upload owners and replace legacy file download URLs."""
from alembic import op
import sqlalchemy as sa

revision = "b2f5d8c03e46"
down_revision = "a1c4e7b92d35"
branch_labels = None
depends_on = None


def upgrade():
    # Existing upload ownership cannot be reconstructed reliably.
    op.add_column("files", sa.Column("uploaded_by", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_files_uploaded_by", "files", "users", ["uploaded_by"], ["id"], ondelete="SET NULL")
    op.create_index("ix_files_uploaded_by", "files", ["uploaded_by"])
    op.execute("UPDATE files SET file_url = '/api/files/' || id::text || '/download'")


def downgrade():
    # Keep private URLs: a schema rollback must not reopen public access.
    op.drop_index("ix_files_uploaded_by", table_name="files")
    op.drop_constraint("fk_files_uploaded_by", "files", type_="foreignkey")
    op.drop_column("files", "uploaded_by")

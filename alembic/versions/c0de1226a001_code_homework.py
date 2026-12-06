"""Store programming assignments and checked submissions."""

import sqlalchemy as sa
from alembic import op

revision = "c0de1226a001"
down_revision = "95cf570de696"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "homework_assignments", sa.Column("code_config", sa.JSON(), nullable=True)
    )
    op.add_column(
        "homework_submissions", sa.Column("code_results", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("homework_submissions", "code_results")
    op.drop_column("homework_assignments", "code_config")

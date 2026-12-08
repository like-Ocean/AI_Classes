"""Unique course enrollments and timezone-aware timestamps

Revision ID: a1c4e7b92d35
Revises: d1b6e0c312ab
Create Date: 2026-12-08 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1c4e7b92d35'
down_revision: Union[str, Sequence[str], None] = 'd1b6e0c312ab'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


DATETIME_COLUMNS = [
    ("users", "created_at"),
    ("courses", "created_at"),
    ("course_applications", "applied_at"),
    ("course_applications", "reviewed_at"),
    ("refresh_tokens", "expires_at"),
    ("refresh_tokens", "created_at"),
    ("comments", "created_at"),
    ("comment_reactions", "created_at"),
    ("course_progress", "last_accessed_at"),
    ("lesson_progress", "completed_at"),
    ("homework_assignments", "deadline"),
    ("homework_assignments", "created_at"),
    ("homework_submissions", "reviewed_at"),
    ("homework_submissions", "submitted_at"),
    ("homework_submissions", "updated_at"),
    ("test_attempts", "started_at"),
    ("test_attempts", "finished_at"),
    ("test_attempts", "blocked_until"),
    ("files", "uploaded_at"),
]


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        DELETE FROM course_enrollments a
        USING course_enrollments b
        WHERE a.id > b.id
          AND a.user_id = b.user_id
          AND a.course_id = b.course_id;
        """
    )
    op.create_unique_constraint(
        "uq_user_course_enrollment",
        "course_enrollments",
        ["user_id", "course_id"],
    )

    for table, column in DATETIME_COLUMNS:
        op.alter_column(
            table,
            column,
            type_=sa.TIMESTAMP(timezone=True),
            existing_type=sa.TIMESTAMP(),
            postgresql_using=f"{column} AT TIME ZONE 'UTC'",
        )


def downgrade() -> None:
    """Downgrade schema."""
    for table, column in reversed(DATETIME_COLUMNS):
        op.alter_column(
            table,
            column,
            type_=sa.TIMESTAMP(),
            existing_type=sa.TIMESTAMP(timezone=True),
            postgresql_using=f"{column} AT TIME ZONE 'UTC'",
        )

    op.drop_constraint("uq_user_course_enrollment", "course_enrollments", type_="unique")

"""Allow a global post notification without a course."""

from alembic import op

revision = 'f7bc22955da9'
down_revision = 'f6ab11844c98'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        ALTER TABLE notifications
            ALTER COLUMN course_id DROP NOT NULL,
            ADD CONSTRAINT ck_notice_course CHECK (course_id IS NOT NULL OR kind = 'new_post') NOT VALID;
    """)


def downgrade():
    # Fail closed if global notices exist. Never delete inbox history on rollback.
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        ALTER TABLE notifications
            ALTER COLUMN course_id SET NOT NULL,
            DROP CONSTRAINT ck_notice_course;
    """)

"""Prevent deleting a test from cascading to student attempts."""
from alembic import op

revision = 'f378ee511f65'
down_revision = 'e267dd400e54'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint('test_attempts_test_id_fkey', 'test_attempts', type_='foreignkey')
    op.create_foreign_key('test_attempts_test_id_fkey', 'test_attempts', 'tests',
                          ['test_id'], ['id'], ondelete='RESTRICT')


def downgrade():
    raise RuntimeError('Attempt history requires a forward migration')

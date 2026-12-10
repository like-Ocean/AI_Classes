"""Track successful removal of temporary upload bytes before releasing reservations."""
from alembic import op
import sqlalchemy as sa

revision = 'f068bd421ae7'
down_revision = 'ef579ac30fd6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('upload_sessions', sa.Column('cleaned_at', sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column('upload_sessions', 'cleaned_at')

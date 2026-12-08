"""Course sessions, attendance, independent grades and edit history."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = 'fa024b7e5a81'
down_revision = 'e9c13a6f4d70'
branch_labels = None
depends_on = None


def actor(name):
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'))


def timestamp(name, nullable=False, default=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=sa.func.now() if default else None)


def upgrade():
    op.create_table('journal_sessions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('course_id', sa.Integer(), sa.ForeignKey('courses.id', ondelete='CASCADE'), nullable=False),
        timestamp('starts_at', default=False),
        sa.Column('timezone', sa.String(64), nullable=False),
        sa.Column('topic', sa.String(255), nullable=False),
        actor('created_by'), actor('updated_by'), timestamp('created_at'), timestamp('updated_at'),
        timestamp('deleted_at', nullable=True, default=False),
        sa.UniqueConstraint('id', 'course_id', name='uq_journal_session_course'))
    op.create_index('ix_journal_sessions_course_starts', 'journal_sessions', ['course_id', 'starts_at'])
    op.create_table('journal_attendance',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('session_id', sa.Integer(), sa.ForeignKey('journal_sessions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('student_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(16), nullable=False), actor('marked_by'), timestamp('marked_at'),
        sa.UniqueConstraint('session_id', 'student_id', name='uq_journal_attendance_student'),
        sa.CheckConstraint("status IN ('present', 'absent', 'late')", name='ck_journal_attendance_status'))
    op.create_table('journal_grades',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('course_id', sa.Integer(), sa.ForeignKey('courses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('student_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('session_id', sa.Integer()), sa.Column('value', sa.Integer(), nullable=False),
        sa.Column('comment', sa.Text()), actor('updated_by'), timestamp('created_at'), timestamp('updated_at'),
        timestamp('deleted_at', nullable=True, default=False),
        sa.CheckConstraint('value BETWEEN 0 AND 100', name='ck_journal_grade_value'),
        sa.ForeignKeyConstraint(['session_id', 'course_id'], ['journal_sessions.id', 'journal_sessions.course_id'],
                                ondelete='CASCADE', name='fk_journal_grade_session_course'))
    op.create_index('ix_journal_grades_course_student', 'journal_grades', ['course_id', 'student_id'])
    op.create_table('journal_history',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('course_id', sa.Integer(), sa.ForeignKey('courses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('entity_type', sa.String(16), nullable=False), sa.Column('record_id', sa.Integer(), nullable=False),
        sa.Column('action', sa.String(16), nullable=False), actor('actor_id'), timestamp('changed_at'),
        sa.Column('before', JSONB()), sa.Column('after', JSONB()),
        sa.CheckConstraint("entity_type IN ('session', 'attendance', 'grade')", name='ck_journal_history_entity'),
        sa.CheckConstraint("action IN ('create', 'update', 'delete')", name='ck_journal_history_action'))
    op.create_index('ix_journal_history_course_id', 'journal_history', ['course_id', 'id'])


def downgrade():
    for table in ('journal_history', 'journal_grades', 'journal_attendance', 'journal_sessions'):
        op.drop_table(table)

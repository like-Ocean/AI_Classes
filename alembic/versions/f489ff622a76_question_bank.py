"""Course question bank and immutable attempt variants."""
from alembic import op

revision = 'f489ff622a76'
down_revision = 'f378ee511f65'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        ALTER TABLE tests ADD COLUMN rules jsonb NOT NULL DEFAULT '{}';
        ALTER TABLE test_attempts ADD COLUMN variant jsonb, ADD COLUMN deadline_at timestamptz;
        CREATE TABLE bank_questions (
            id serial PRIMARY KEY,
            tenant_id integer NOT NULL DEFAULT coalesce(request_tenant(),1) REFERENCES tenants(id),
            course_id integer NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
            category varchar(100) NOT NULL,
            difficulty varchar(10) NOT NULL CHECK (difficulty IN ('easy','medium','hard')),
            content jsonb NOT NULL,
            generated_by_nn boolean NOT NULL
        );
        CREATE INDEX ix_bank_questions_tenant_id ON bank_questions(tenant_id);
        CREATE INDEX ix_bank_questions_course_id ON bank_questions(course_id);
        ALTER TABLE bank_questions ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_rows ON bank_questions TO lotos_tenant_api
            USING (tenant_id=request_tenant()) WITH CHECK (tenant_id=request_tenant());
        GRANT SELECT,INSERT,UPDATE,DELETE ON bank_questions TO lotos_tenant_api;
        GRANT USAGE,SELECT ON SEQUENCE bank_questions_id_seq TO lotos_tenant_api;
    """)


def downgrade():
    raise RuntimeError('Removing attempt variants would invalidate existing results')

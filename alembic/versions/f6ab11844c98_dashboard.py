"""Daily material visits and successful AI operations."""
from alembic import op

revision = 'f6ab11844c98'
down_revision = 'f59a00733b87'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        CREATE TABLE material_visits (
            tenant_id integer NOT NULL REFERENCES tenants(id),
            user_id integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            material_id integer NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
            day date NOT NULL,
            last_visit timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, user_id, material_id, day)
        );
        CREATE INDEX ix_visits_material ON material_visits(material_id);
        CREATE INDEX ix_visits_time ON material_visits(tenant_id,last_visit);
        CREATE TABLE ai_generations (
            id bigserial PRIMARY KEY,
            tenant_id integer NOT NULL REFERENCES tenants(id),
            kind text NOT NULL CHECK (kind IN ('test','bank','feedback')),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_ai_generations_time ON ai_generations(tenant_id, created_at);
        ALTER TABLE material_visits ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ai_generations ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_rows ON material_visits TO lotos_tenant_api
            USING (tenant_id=request_tenant()) WITH CHECK (tenant_id=request_tenant());
        CREATE POLICY tenant_rows ON ai_generations TO lotos_tenant_api
            USING (tenant_id=request_tenant()) WITH CHECK (tenant_id=request_tenant());
        GRANT SELECT, INSERT, UPDATE ON material_visits TO lotos_tenant_api;
        GRANT SELECT, INSERT ON ai_generations TO lotos_tenant_api;
        GRANT USAGE, SELECT ON SEQUENCE ai_generations_id_seq TO lotos_tenant_api;
    """)


def downgrade():
    raise RuntimeError('Removing dashboard data would discard activity history')

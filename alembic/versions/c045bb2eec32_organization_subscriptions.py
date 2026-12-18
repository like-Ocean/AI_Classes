"""Time-bounded organization subscriptions and plan storage limits."""
from alembic import op

revision = 'c045bb2eec32'
down_revision = 'b934aa1ddb21'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE plans ADD COLUMN theme_versions boolean NOT NULL DEFAULT false;
        ALTER TABLE plans ADD COLUMN storage_limit_bytes bigint NOT NULL DEFAULT 5368709120
            CHECK(storage_limit_bytes > 0);
        UPDATE plans SET theme_versions=true WHERE name IN ('Plus','Pro');
        UPDATE plans SET storage_limit_bytes=21474836480 WHERE name='Plus';
        UPDATE plans SET storage_limit_bytes=53687091200 WHERE name='Pro';
        CREATE TABLE subscriptions(
            tenant_id integer PRIMARY KEY REFERENCES tenants ON DELETE CASCADE,
            status varchar(16) NOT NULL DEFAULT 'active',
            starts_at timestamptz NOT NULL DEFAULT now(), ends_at timestamptz,
            revision integer NOT NULL DEFAULT 1, updated_by integer REFERENCES users ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_subscription_status CHECK(status IN ('active','suspended')),
            CONSTRAINT ck_subscription_period CHECK(ends_at IS NULL OR ends_at>starts_at),
            CONSTRAINT ck_subscription_revision CHECK(revision>=1));
        INSERT INTO subscriptions(tenant_id) SELECT id FROM tenants;
        CREATE FUNCTION initialize_subscription() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN INSERT INTO subscriptions(tenant_id) VALUES(NEW.id); RETURN NEW; END $$;
        CREATE TRIGGER initialize_subscription AFTER INSERT ON tenants
            FOR EACH ROW EXECUTE FUNCTION initialize_subscription();
        GRANT SELECT,INSERT,UPDATE ON subscriptions TO lotos_tenant_api;
        ALTER TABLE subscriptions ENABLE ROW LEVEL SECURITY;
        CREATE POLICY subscription_management ON subscriptions TO lotos_tenant_api USING(true);
        CREATE FUNCTION organization_storage(target integer) RETURNS TABLE(used numeric,reserved numeric)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
            SELECT (SELECT coalesce(sum(file_size),0) FROM public.files WHERE tenant_id=target),
                   (SELECT coalesce(sum(total_bytes),0) FROM public.upload_sessions
                    WHERE tenant_id=target AND status!='completed' AND cleaned_at IS NULL)
        $$;
        REVOKE ALL ON FUNCTION organization_storage(integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION organization_storage(integer) TO lotos_tenant_api;
    """)


def downgrade():
    raise RuntimeError('Organization subscriptions require a forward migration')

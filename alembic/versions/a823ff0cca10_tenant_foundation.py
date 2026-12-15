"""Organization ownership, memberships and request isolation for existing education data."""
import sqlalchemy as sa
from alembic import op

revision = 'a823ff0cca10'
down_revision = 'f068bd421ae7'
branch_labels = depends_on = None

# Fixed inventory at this revision, including tables accessed via Core SQL and joins.
SCOPED = """
courses modules materials material_files material_transcriptions course_themes
course_enrollments course_editors course_applications course_progress lesson_progress
files upload_sessions jobs job_attempts presentation_artifacts transcription_artifacts lecture_summary_artifacts
posts comments comment_reactions tests questions answer_options test_attempts question_attempts test_attempt_feedbacks
homework_assignments homework_submissions homework_submission_files journal_sessions journal_grades journal_history
journal_attendance document_requests document_recipients refresh_tokens
""".split()


def upgrade():
    op.execute("""
        CREATE TABLE plans(name varchar(16) PRIMARY KEY, lecture_summaries boolean NOT NULL);
        INSERT INTO plans VALUES ('Default',false),('Plus',true),('Pro',true);
        CREATE TABLE tenants(id serial PRIMARY KEY, name varchar(160) NOT NULL,
            plan varchar(16) NOT NULL DEFAULT 'Default' REFERENCES plans(name));
        INSERT INTO tenants(name,plan) VALUES ('Лотос','Pro');
        CREATE TABLE domains(hostname varchar(253) PRIMARY KEY, tenant_id integer NOT NULL REFERENCES tenants);
        CREATE INDEX ix_domains_tenant_id ON domains(tenant_id);
        INSERT INTO domains VALUES ('localhost',1),('127.0.0.1',1),('::1',1);
        CREATE TABLE tenant_memberships(tenant_id integer REFERENCES tenants,
            user_id integer REFERENCES users ON DELETE CASCADE, role_id integer NOT NULL REFERENCES roles,
            PRIMARY KEY(tenant_id,user_id));
        CREATE FUNCTION request_tenant() RETURNS integer LANGUAGE sql STABLE AS
            $$ SELECT nullif(current_setting('lotos.tenant_id', true),'')::integer $$;
        CREATE FUNCTION effective_tenant_role(account integer, fallback integer) RETURNS integer LANGUAGE sql STABLE AS
            $$ SELECT coalesce((SELECT role_id FROM tenant_memberships WHERE user_id=account AND tenant_id=request_tenant()),fallback) $$;
        ALTER TABLE users ADD COLUMN home_tenant_id integer NOT NULL DEFAULT coalesce(request_tenant(),1) REFERENCES tenants;
        INSERT INTO tenant_memberships SELECT 1,id,role_id FROM users;
        CREATE FUNCTION sync_home_membership() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO tenant_memberships VALUES(NEW.home_tenant_id,NEW.id,NEW.role_id)
            ON CONFLICT (tenant_id,user_id) DO UPDATE SET role_id=excluded.role_id;
            RETURN NEW;
        END $$;
        CREATE TRIGGER sync_home_membership AFTER INSERT OR UPDATE OF role_id ON users
            FOR EACH ROW EXECUTE FUNCTION sync_home_membership();
        DO $$ BEGIN
            IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='lotos_tenant_api') THEN
                CREATE ROLE lotos_tenant_api NOLOGIN NOBYPASSRLS;
            ELSIF EXISTS(SELECT FROM pg_roles WHERE rolname='lotos_tenant_api' AND
                (rolsuper OR rolbypassrls OR rolcanlogin OR rolcreaterole OR rolcreatedb)) THEN
                RAISE EXCEPTION 'Unsafe existing lotos_tenant_api role';
            END IF;
        END $$;
        GRANT lotos_tenant_api TO CURRENT_USER;
        GRANT USAGE ON SCHEMA public TO lotos_tenant_api;
        GRANT SELECT ON plans,roles,worker_heartbeats TO lotos_tenant_api;
        GRANT SELECT,INSERT,UPDATE ON domains,tenant_memberships,tenants TO lotos_tenant_api;
        GRANT SELECT,INSERT,UPDATE,DELETE ON users TO lotos_tenant_api;
        GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO lotos_tenant_api;
        ALTER TABLE users ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_users ON users TO lotos_tenant_api
            USING (home_tenant_id=request_tenant() OR EXISTS(SELECT FROM tenant_memberships m
                WHERE m.tenant_id=request_tenant() AND m.user_id=users.id)
                OR role_id=(SELECT id FROM roles WHERE name='admin'));
    """)
    for table in SCOPED:
        op.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON {table} TO lotos_tenant_api')
        op.execute(f'ALTER TABLE {table} ADD COLUMN tenant_id integer NOT NULL DEFAULT coalesce(request_tenant(),1) REFERENCES tenants')
        op.execute(f'CREATE INDEX ix_{table}_tenant_id ON {table}(tenant_id)')
        op.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY tenant_rows ON {table} TO lotos_tenant_api USING (tenant_id=request_tenant())')
    op.execute("""
        CREATE FUNCTION storage_totals(account integer) RETURNS TABLE(used numeric,reserved numeric)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
            SELECT (SELECT coalesce(sum(file_size),0) FROM public.files WHERE uploaded_by=account),
                   (SELECT coalesce(sum(total_bytes),0) FROM public.upload_sessions
                    WHERE created_by=account AND status!='completed' AND cleaned_at IS NULL)
        $$;
        CREATE FUNCTION revoke_account_tokens(account integer) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
            UPDATE public.refresh_tokens SET is_revoked=true WHERE user_id=account AND NOT is_revoked
        $$;
        REVOKE ALL ON FUNCTION storage_totals(integer), revoke_account_tokens(integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION storage_totals(integer), revoke_account_tokens(integer) TO lotos_tenant_api;
    """)
    # Worker connects as owner. Inherit organization from persisted parent on inserts,
    # including artifact publication, queue attempts and applied transcripts.
    inspector = sa.inspect(op.get_bind())
    for table in SCOPED:
        checks = []
        for fk in inspector.get_foreign_keys(table):
            parent = fk['referred_table']
            if parent not in SCOPED and parent != 'users':
                continue
            column = fk['constrained_columns'][0]
            key = fk['referred_columns'][0]
            if parent == 'users':
                checks.append(f"""
                IF NEW.{column} IS NOT NULL AND request_tenant() IS NOT NULL AND
                    NOT EXISTS(SELECT FROM users WHERE id=NEW.{column}) THEN
                    RAISE foreign_key_violation USING MESSAGE='User outside organization';
                END IF;""")
            else:
                checks.append(f"""
                IF NEW.{column} IS NOT NULL THEN
                    SELECT tenant_id INTO parent_id FROM {parent} WHERE {key}=NEW.{column};
                    IF parent_id IS NULL OR (scope_id IS NOT NULL AND parent_id<>scope_id) THEN
                        RAISE foreign_key_violation USING MESSAGE='Related record outside organization';
                    END IF;
                    scope_id := parent_id;
                END IF;""")
        body = '\n'.join(checks)
        op.execute(f"""
            CREATE FUNCTION scope_{table}() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE parent_id integer; scope_id integer := request_tenant();
            BEGIN
                IF TG_OP='UPDATE' THEN scope_id := OLD.tenant_id; END IF;
                {body}
                NEW.tenant_id := coalesce(scope_id,NEW.tenant_id);
                RETURN NEW;
            END $$;
            CREATE TRIGGER scope_record BEFORE INSERT OR UPDATE ON {table}
                FOR EACH ROW EXECUTE FUNCTION scope_{table}();
        """)


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT count(*) FROM tenants')) > 1:
        raise RuntimeError('Downgrade would merge organizations')
    for table in reversed(SCOPED):
        op.execute(f'DROP TRIGGER scope_record ON {table}; DROP FUNCTION scope_{table}(); '
                   f'DROP POLICY tenant_rows ON {table}; ALTER TABLE {table} DISABLE ROW LEVEL SECURITY; '
                   f'ALTER TABLE {table} DROP COLUMN tenant_id')
    op.execute("""
        DROP FUNCTION storage_totals(integer), revoke_account_tokens(integer);
        DROP POLICY tenant_users ON users;
        ALTER TABLE users DISABLE ROW LEVEL SECURITY;
        DROP TRIGGER sync_home_membership ON users;
        DROP FUNCTION sync_home_membership();
        ALTER TABLE users DROP COLUMN home_tenant_id;
        DROP FUNCTION effective_tenant_role(integer,integer);
        DROP TABLE tenant_memberships,domains,tenants,plans;
        DROP FUNCTION request_tenant();
    """)

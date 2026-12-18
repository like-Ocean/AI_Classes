"""Immutable course releases and isolated optimistic drafts."""
import sqlalchemy as sa
from alembic import op

revision = 'b934aa1ddb21'
down_revision = 'a823ff0cca10'
branch_labels = depends_on = None

SNAPSHOT_SQL = """
SELECT jsonb_build_object('schema_version',1,'title',c.title,'description',c.description,'img_url',c.img_url,
'modules', coalesce((SELECT jsonb_agg(jsonb_build_object(
'id',m.id,'title',m.title,'position',m.position,
'materials',coalesce((SELECT jsonb_agg(jsonb_build_object(
'id',a.id,'title',a.title,'type',a.type,'position',a.position,'content_url',a.content_url,
'text_content',a.text_content,'transcript',a.transcript,
'file_ids',coalesce((SELECT jsonb_agg(f.file_id ORDER BY f.id) FROM material_files f WHERE f.material_id=a.id),'[]'),
'homework',coalesce((SELECT jsonb_agg(jsonb_build_object('id',h.id,'description',h.description,
'allowed_formats',h.allowed_formats,'deadline',h.deadline,'code_config',h.code_config) ORDER BY h.id)
FROM homework_assignments h WHERE h.material_id=a.id AND h.active),'[]'),
'tests',coalesce((SELECT jsonb_agg(jsonb_build_object('id',t.id,'title',t.title,
'num_questions',t.num_questions,'time_limit_seconds',t.time_limit_seconds,
'pass_threshold',t.pass_threshold,'status',t.status,'generated_by_nn',t.generated_by_nn,
'questions',coalesce((SELECT jsonb_agg(jsonb_build_object('id',q.id,'text',q.text,'type',q.type,
'position',q.position,'hint_text',q.hint_text,'options',coalesce(
(SELECT jsonb_agg(jsonb_build_object('id',o.id,'content',o.content,'is_correct',o.is_correct) ORDER BY o.id)
FROM answer_options o WHERE o.question_id=q.id),'[]')) ORDER BY q.position,q.id) FROM questions q WHERE q.test_id=t.id),'[]')) ORDER BY t.id) FROM tests t WHERE t.material_id=a.id AND t.active),'[]')
) ORDER BY a.position,a.id) FROM materials a WHERE a.module_id=m.id AND a.active),'[]')
) ORDER BY m.position,m.id) FROM modules m WHERE m.course_id=c.id AND m.active),'[]'),
'theme',(SELECT jsonb_build_object('schema_version',v.schema_version,'palette',v.palette,'logo_file_id',v.logo_file_id)
FROM course_themes v WHERE v.course_id=c.id))
FROM courses c WHERE c.id=target
"""


def upgrade():
    op.execute("""
        ALTER TABLE courses ADD COLUMN versioned boolean NOT NULL DEFAULT false;
        ALTER TABLE courses ADD COLUMN published_number integer;
        ALTER TABLE modules ADD COLUMN active boolean NOT NULL DEFAULT true;
        ALTER TABLE materials ADD COLUMN active boolean NOT NULL DEFAULT true;
        ALTER TABLE tests ADD COLUMN active boolean NOT NULL DEFAULT true;
        ALTER TABLE homework_assignments ADD COLUMN active boolean NOT NULL DEFAULT true;
        CREATE TABLE course_versions (
            id serial PRIMARY KEY, tenant_id integer NOT NULL DEFAULT coalesce(request_tenant(),1) REFERENCES tenants,
            course_id integer NOT NULL REFERENCES courses ON DELETE RESTRICT,
            number integer NOT NULL, content jsonb NOT NULL, message varchar(500) NOT NULL DEFAULT '',
            published_by integer REFERENCES users ON DELETE SET NULL, restored_from integer REFERENCES course_versions,
            created_at timestamptz NOT NULL DEFAULT now(), CONSTRAINT uq_course_version_number UNIQUE(course_id,number));
        CREATE TABLE course_drafts (
            course_id integer PRIMARY KEY REFERENCES courses ON DELETE CASCADE,
            tenant_id integer NOT NULL DEFAULT coalesce(request_tenant(),1) REFERENCES tenants,
            revision integer NOT NULL DEFAULT 1, content jsonb NOT NULL,
            updated_by integer REFERENCES users ON DELETE SET NULL);
        CREATE TABLE course_version_files (
            version_id integer REFERENCES course_versions ON DELETE CASCADE,
            file_id integer REFERENCES files ON DELETE RESTRICT, tenant_id integer NOT NULL REFERENCES tenants,
            PRIMARY KEY(version_id,file_id));
        CREATE TABLE course_draft_files (
            course_id integer REFERENCES course_drafts ON DELETE CASCADE,
            file_id integer REFERENCES files ON DELETE RESTRICT, tenant_id integer NOT NULL REFERENCES tenants,
            PRIMARY KEY(course_id,file_id));
    """)
    for table in ('course_versions', 'course_drafts', 'course_version_files', 'course_draft_files'):
        op.execute(f"""
            CREATE INDEX ix_{table}_tenant_id ON {table}(tenant_id);
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY tenant_rows ON {table} TO lotos_tenant_api USING (tenant_id=request_tenant());
            GRANT SELECT,INSERT,UPDATE,DELETE ON {table} TO lotos_tenant_api;
        """)
    op.execute('CREATE INDEX ix_course_versions_course_id ON course_versions(course_id)')
    op.execute('GRANT USAGE,SELECT ON SEQUENCE course_versions_id_seq TO lotos_tenant_api')
    op.execute(f'CREATE FUNCTION snapshot_course(target integer) RETURNS jsonb LANGUAGE sql STABLE AS $$ {SNAPSHOT_SQL} $$')
    op.execute("""
        INSERT INTO course_versions(tenant_id,course_id,number,content,message)
            SELECT tenant_id,id,1,snapshot_course(id),'Initial published version' FROM courses;
        INSERT INTO course_version_files(version_id,file_id,tenant_id)
            SELECT v.id,f.file_id,v.tenant_id FROM course_versions v
            JOIN modules m ON m.course_id=v.course_id JOIN materials a ON a.module_id=m.id
            JOIN material_files f ON f.material_id=a.id
            UNION SELECT v.id,t.logo_file_id,v.tenant_id FROM course_versions v JOIN course_themes t ON t.course_id=v.course_id
            WHERE t.logo_file_id IS NOT NULL;
        UPDATE courses SET versioned=true,published_number=1;
        CREATE FUNCTION immutable_course_version() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP='UPDATE' AND NEW.published_by IS NULL AND
                (to_jsonb(NEW)-'published_by')=(to_jsonb(OLD)-'published_by') THEN RETURN NEW; END IF;
            RAISE check_violation USING MESSAGE='Published versions are immutable', CONSTRAINT='course_version_immutable';
        END $$;
        CREATE TRIGGER immutable_version BEFORE UPDATE OR DELETE ON course_versions
            FOR EACH ROW EXECUTE FUNCTION immutable_course_version();
        CREATE FUNCTION require_course_draft() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE target integer; frozen boolean;
        BEGIN
            IF current_setting('lotos.publish_write',true)='on' THEN
                IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
            END IF;
            IF TG_TABLE_NAME='courses' THEN
                target := OLD.id;
            ELSE
                IF TG_OP='DELETE' THEN target := (to_jsonb(OLD)->>TG_ARGV[0])::integer;
                ELSE target := (to_jsonb(NEW)->>TG_ARGV[0])::integer; END IF;
                IF TG_ARGV[1]='module' THEN SELECT course_id INTO target FROM modules WHERE id=target;
                ELSIF TG_ARGV[1]='material' THEN
                    SELECT m.course_id INTO target FROM materials a JOIN modules m ON m.id=a.module_id WHERE a.id=target;
                ELSIF TG_ARGV[1]='test' THEN
                    SELECT m.course_id INTO target FROM tests t LEFT JOIN materials a ON a.id=t.material_id JOIN modules m ON m.id=coalesce(t.module_id,a.module_id) WHERE t.id=target;
                ELSIF TG_ARGV[1]='question' THEN
                    SELECT m.course_id INTO target FROM questions q JOIN tests t ON t.id=q.test_id
                        LEFT JOIN materials a ON a.id=t.material_id JOIN modules m ON m.id=coalesce(t.module_id,a.module_id) WHERE q.id=target;
                END IF;
            END IF;
            SELECT versioned INTO frozen FROM courses WHERE id=target FOR UPDATE;
            IF frozen THEN
                RAISE check_violation USING MESSAGE='Edit the course draft',CONSTRAINT='course_draft_required';
            END IF;
            IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
        END $$;
        CREATE TRIGGER require_draft BEFORE UPDATE OR DELETE ON courses FOR EACH ROW
            EXECUTE FUNCTION require_course_draft();
    """)
    for table, column, parent in (
        ('modules','course_id','course'), ('materials','module_id','module'), ('tests','module_id','module'),
        ('material_files','material_id','material'), ('questions','test_id','test'),
        ('answer_options','question_id','question'), ('homework_assignments','course_id','course'),
        ('course_themes','course_id','course')):
        op.execute(f"""
            CREATE TRIGGER require_draft BEFORE INSERT OR UPDATE OR DELETE ON {table}
                FOR EACH ROW EXECUTE FUNCTION require_course_draft('{column}','{parent}');
        """)


def downgrade():
    raise RuntimeError('Course publication history requires a forward migration')

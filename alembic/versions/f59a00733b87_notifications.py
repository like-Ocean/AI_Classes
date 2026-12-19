"""Tenant inbox, opt-in email outbox and comment replies."""
from alembic import op

revision = 'f59a00733b87'
down_revision = 'f489ff622a76'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        ALTER TABLE comments ADD COLUMN parent_id integer REFERENCES comments(id) ON DELETE SET NULL;
        CREATE INDEX ix_comments_parent ON comments(parent_id) WHERE parent_id IS NOT NULL;

        CREATE TABLE notification_settings (
            tenant_id integer NOT NULL REFERENCES tenants(id),
            user_id integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind text NOT NULL,
            in_app boolean NOT NULL,
            email boolean NOT NULL,
            PRIMARY KEY (tenant_id,user_id,kind)
        );
        CREATE TABLE notifications (
            id bigserial PRIMARY KEY,
            tenant_id integer NOT NULL REFERENCES tenants(id),
            user_id integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            course_id integer NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
            kind text NOT NULL,
            entity_id integer NOT NULL,
            event_key text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            read_at timestamptz,
            in_app boolean NOT NULL,
            email_due timestamptz,
            attempts integer NOT NULL DEFAULT 0,
            sent_at timestamptz,
            UNIQUE (tenant_id,user_id,kind,entity_id,event_key)
        );
        CREATE INDEX ix_notifications_inbox ON notifications(tenant_id,user_id,id DESC) WHERE in_app;
        CREATE INDEX ix_notifications_due ON notifications(email_due) WHERE email_due IS NOT NULL;
        CREATE INDEX ix_notifications_course ON notifications(course_id);
        ALTER TABLE notification_settings ENABLE ROW LEVEL SECURITY;
        ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_rows ON notifications TO lotos_tenant_api
            USING (tenant_id=request_tenant()) WITH CHECK (tenant_id=request_tenant());
        CREATE POLICY tenant_rows ON notification_settings TO lotos_tenant_api
            USING (tenant_id=request_tenant()) WITH CHECK (tenant_id=request_tenant());
        GRANT SELECT, INSERT, UPDATE ON notification_settings, notifications TO lotos_tenant_api;
        GRANT USAGE, SELECT ON SEQUENCE notifications_id_seq TO lotos_tenant_api;

        -- One recipient or the current roster of a course. Never cross a tenant boundary.
        CREATE FUNCTION enqueue_notice(org integer, course integer, recipient integer,
                                       category text, entity integer, token text DEFAULT '')
        RETURNS void LANGUAGE sql AS $$
            INSERT INTO notifications(tenant_id,user_id,course_id,kind,entity_id,event_key,in_app,email_due)
            SELECT org, r.uid, course, category, entity, token, coalesce(s.in_app,true),
                   CASE WHEN s.email THEN now() END
            FROM (
                SELECT recipient AS uid WHERE recipient IS NOT NULL
                UNION ALL
                SELECT user_id FROM course_enrollments
                WHERE recipient IS NULL AND course_id=course AND tenant_id=org
            ) r
            JOIN tenant_memberships m ON m.tenant_id=org AND m.user_id=r.uid
            JOIN courses c ON c.tenant_id=org AND c.id=course
            LEFT JOIN notification_settings s ON s.tenant_id=org AND s.user_id=r.uid AND s.kind=category
            WHERE coalesce(s.in_app,true) OR s.email
            ON CONFLICT DO NOTHING;
        $$;

        CREATE FUNCTION capture_notice() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            cid integer;
            uid integer;
            category text;
            entity integer := NEW.id;
            token text := '';
        BEGIN
            CASE TG_TABLE_NAME
            WHEN 'course_enrollments' THEN
                cid := NEW.course_id; uid := NEW.user_id; category := 'enrolled';
            WHEN 'course_applications' THEN
                IF NEW.status <> 'rejected' OR OLD.status = NEW.status THEN RETURN NEW; END IF;
                cid := NEW.course_id; uid := NEW.user_id; category := 'rejected';
                token := NEW.reviewed_at::text;
            WHEN 'materials' THEN
                IF NOT NEW.active THEN RETURN NEW; END IF;
                SELECT course_id INTO cid FROM modules WHERE id=NEW.module_id AND tenant_id=NEW.tenant_id;
                category := 'material';
            WHEN 'tests' THEN
                IF NEW.status <> 'published' OR NOT NEW.active THEN RETURN NEW; END IF;
                IF TG_OP='UPDATE' AND OLD.status=NEW.status THEN RETURN NEW; END IF;
                SELECT course_id INTO cid FROM modules WHERE id=NEW.module_id AND tenant_id=NEW.tenant_id;
                category := 'test';
            WHEN 'test_attempts' THEN
                IF NEW.finished_at IS NULL OR OLD.finished_at IS NOT NULL THEN RETURN NEW; END IF;
                SELECT m.course_id INTO cid FROM tests t JOIN modules m ON m.id=t.module_id
                  WHERE t.id=NEW.test_id AND t.tenant_id=NEW.tenant_id;
                uid := NEW.user_id; category := 'result';
            WHEN 'homework_assignments' THEN
                IF NOT NEW.active THEN RETURN NEW; END IF;
                cid := NEW.course_id; category := 'homework';
            WHEN 'homework_submissions' THEN
                IF NEW.review_result IS NULL OR NEW.reviewed_at IS NULL OR
                   OLD.reviewed_at IS NOT DISTINCT FROM NEW.reviewed_at THEN RETURN NEW; END IF;
                SELECT course_id INTO cid FROM homework_assignments
                  WHERE id=NEW.assignment_id AND tenant_id=NEW.tenant_id;
                uid := NEW.student_id; category := 'review'; token := NEW.reviewed_at::text;
            WHEN 'journal_grades' THEN
                IF NEW.deleted_at IS NOT NULL THEN RETURN NEW; END IF;
                IF TG_OP='UPDATE' AND OLD.value=NEW.value THEN RETURN NEW; END IF;
                cid := NEW.course_id; uid := NEW.student_id; category := 'grade'; token := NEW.updated_at::text;
            WHEN 'journal_sessions' THEN
                cid := NEW.course_id; token := NEW.updated_at::text;
                IF TG_OP='INSERT' THEN category := 'session';
                ELSIF NEW.deleted_at IS NOT NULL AND OLD.deleted_at IS NULL THEN category := 'cancelled';
                ELSIF NEW.deleted_at IS NULL AND
                    (OLD.starts_at,OLD.topic,OLD.timezone) IS DISTINCT FROM (NEW.starts_at,NEW.topic,NEW.timezone)
                    THEN category := 'rescheduled';
                ELSE RETURN NEW; END IF;
            WHEN 'comments','comment_reactions' THEN
                IF TG_TABLE_NAME='comments' THEN
                    IF NEW.parent_id IS NULL THEN RETURN NEW; END IF;
                    entity := NEW.parent_id; category := 'reply';
                ELSE
                    IF TG_OP='UPDATE' AND OLD.is_like=NEW.is_like THEN RETURN NEW; END IF;
                    entity := NEW.comment_id; category := 'reaction';
                END IF;
                SELECT c.user_id,m.course_id INTO uid,cid FROM comments c
                  LEFT JOIN materials a ON a.id=c.material_id
                  LEFT JOIN tests t ON t.id=c.test_id
                  JOIN modules m ON m.id=coalesce(a.module_id,t.module_id)
                  WHERE c.id=entity AND c.tenant_id=NEW.tenant_id;
                IF uid IS NULL OR uid=NEW.user_id THEN RETURN NEW; END IF;
                token := NEW.id::text;
                IF category='reaction' THEN token := token || ':' || NEW.is_like::text; END IF;
            END CASE;
            PERFORM enqueue_notice(NEW.tenant_id,cid,uid,category,entity,coalesce(token,''));
            RETURN NEW;
        END $$;
    """)
    for table, events in {
        'course_enrollments': 'INSERT', 'course_applications': 'UPDATE OF status',
        'materials': 'INSERT', 'tests': 'INSERT OR UPDATE OF status',
        'test_attempts': 'UPDATE OF finished_at', 'homework_assignments': 'INSERT',
        'homework_submissions': 'UPDATE OF reviewed_at', 'journal_grades': 'INSERT OR UPDATE OF value',
        'journal_sessions': 'INSERT OR UPDATE', 'comments': 'INSERT',
        'comment_reactions': 'INSERT OR UPDATE OF is_like',
    }.items():
        op.execute(f'CREATE TRIGGER capture_notice AFTER {events} ON {table} '
                   'FOR EACH ROW EXECUTE FUNCTION capture_notice()')


def downgrade():
    raise RuntimeError('Removing notifications would discard delivery and reply history')

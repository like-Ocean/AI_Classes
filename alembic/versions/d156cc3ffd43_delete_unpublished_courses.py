"""Allow deletion of never-published courses while preserving publication history."""
from alembic import op

revision = 'd156cc3ffd43'
down_revision = 'c045bb2eec32'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION protect_published_course_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.published_number IS NOT NULL OR
                EXISTS(SELECT 1 FROM course_versions WHERE course_id=OLD.id) THEN
                RAISE check_violation USING MESSAGE='Published courses cannot be deleted',
                    CONSTRAINT='course_draft_required';
            END IF;
            RETURN OLD;
        END $$;
        DROP TRIGGER require_draft ON courses;
        CREATE TRIGGER require_draft BEFORE UPDATE ON courses FOR EACH ROW
            EXECUTE FUNCTION require_course_draft();
        CREATE TRIGGER protect_published_delete BEFORE DELETE ON courses FOR EACH ROW
            EXECUTE FUNCTION protect_published_course_delete();
    """)


def downgrade():
    raise RuntimeError('Course deletion protection requires a forward migration')

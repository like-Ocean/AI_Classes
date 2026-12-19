"""Apply media results once, under the same locks as course publication."""
from alembic import op

revision = 'e267dd400e54'
down_revision = 'd156cc3ffd43'
branch_labels = depends_on = None


def upgrade():
    op.execute(r"""
        CREATE TABLE material_documents (
            material_id integer REFERENCES materials ON DELETE CASCADE,
            file_id integer REFERENCES files ON DELETE CASCADE,
            tenant_id integer NOT NULL REFERENCES tenants,
            PRIMARY KEY (material_id, file_id)
        );
        CREATE INDEX ix_material_documents_file ON material_documents(file_id);
        ALTER TABLE material_documents ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_rows ON material_documents TO lotos_tenant_api
            USING (tenant_id=request_tenant());
        GRANT SELECT, INSERT ON material_documents TO lotos_tenant_api;

        -- Older attachments may have been appended synchronously.
        INSERT INTO material_documents
        SELECT DISTINCT mf.material_id, mf.file_id, mf.tenant_id
        FROM material_files mf JOIN materials m ON m.id=mf.material_id
        JOIN files f ON f.id=mf.file_id
        WHERE coalesce(m.text_content,'') NOT IN ('','string')
          AND f.original_filename ~* '\.(pdf|docx?|txt|jpg|jpeg|png)$';

        CREATE FUNCTION lock_media_targets(source_id integer) RETURNS integer[]
        LANGUAGE plpgsql AS $$
        DECLARE targets integer[];
        BEGIN
            PERFORM c.id FROM courses c JOIN modules u ON u.course_id=c.id
                JOIN materials m ON m.module_id=u.id JOIN material_files mf ON mf.material_id=m.id
                WHERE mf.file_id=source_id ORDER BY c.id FOR UPDATE OF c;
            SELECT ARRAY(SELECT m.id FROM materials m JOIN material_files mf ON mf.material_id=m.id
                WHERE mf.file_id=source_id ORDER BY m.id FOR UPDATE OF m) INTO targets;
            -- A concurrent attach either sees the completed cache or commits before this lock.
            PERFORM id FROM files WHERE id=source_id FOR UPDATE;
            IF EXISTS (SELECT 1 FROM material_files mf WHERE mf.file_id=source_id
                       AND NOT (mf.material_id=ANY(targets))) THEN
                RAISE serialization_failure USING MESSAGE='Media targets changed during completion';
            END IF;
            RETURN targets;
        END $$;

        CREATE FUNCTION apply_media_text(source_id integer, targets integer[], body text, transcript_id uuid)
        RETURNS void LANGUAGE plpgsql AS $$
        DECLARE target record;
        BEGIN
            IF coalesce(body,'')='' THEN RETURN; END IF;
            FOR target IN
                SELECT m.id, m.tenant_id FROM materials m
                JOIN modules u ON u.id=m.module_id JOIN courses c ON c.id=u.course_id
                JOIN material_files mf ON mf.material_id=m.id JOIN files f ON f.id=mf.file_id
                WHERE m.id=ANY(targets) AND f.id=source_id AND f.tenant_id=m.tenant_id
                    AND NOT c.versioned AND m.active ORDER BY m.id FOR UPDATE OF m
            LOOP
                IF transcript_id IS NULL THEN
                    INSERT INTO material_documents VALUES (target.id,source_id,target.tenant_id)
                        ON CONFLICT DO NOTHING;
                    IF FOUND THEN
                        UPDATE materials SET text_content=CASE WHEN coalesce(text_content,'') IN ('','string')
                            THEN body ELSE text_content || E'\n\n--- Следующий файл ---\n\n' || body END
                            WHERE id=target.id;
                    END IF;
                ELSE
                    INSERT INTO material_transcriptions(material_id,file_id,artifact_id,tenant_id)
                        VALUES (target.id,source_id,transcript_id,target.tenant_id) ON CONFLICT DO NOTHING;
                    IF FOUND THEN
                        UPDATE materials SET transcript=CASE WHEN coalesce(transcript,'')=''
                            THEN body ELSE transcript || E'\n\n--- Следующее видео ---\n\n' || body END
                            WHERE id=target.id;
                    END IF;
                END IF;
            END LOOP;
        END $$;
    """)


def downgrade():
    raise RuntimeError('Media results require a forward migration')

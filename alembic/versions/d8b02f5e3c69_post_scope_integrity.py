"""Delete course posts with their course and enforce audience consistency."""
from alembic import op
import sqlalchemy as sa

revision = "d8b02f5e3c69"
down_revision = "c7a91e4d2b58"
branch_labels = None
depends_on = None


def _replace_course_fk(ondelete):
    foreign_keys = sa.inspect(op.get_bind()).get_foreign_keys("posts")
    course_fk = next(fk for fk in foreign_keys if fk["constrained_columns"] == ["course_id"])
    op.drop_constraint(course_fk["name"], "posts", type_="foreignkey")
    op.create_foreign_key(
        "fk_posts_course_id", "posts", "courses", ["course_id"], ["id"], ondelete=ondelete
    )


def upgrade():
    # A course post whose course was already deleted has no valid audience.
    op.execute("DELETE FROM posts WHERE audience_type = 'course' AND course_id IS NULL")
    op.execute("UPDATE posts SET course_id = NULL WHERE audience_type = 'global' AND course_id IS NOT NULL")
    _replace_course_fk("CASCADE")
    op.create_check_constraint(
        "ck_posts_audience_course", "posts",
        "(audience_type = 'global' AND course_id IS NULL) OR "
        "(audience_type = 'course' AND course_id IS NOT NULL)",
    )


def downgrade():
    op.drop_constraint("ck_posts_audience_course", "posts", type_="check")
    _replace_course_fk("SET NULL")
    # Removed orphan posts cannot be reconstructed by a schema downgrade.

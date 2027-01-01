from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert

from models import (Course, CourseEditor, CourseEnrollment, Membership, Notification,
                    NotificationSetting, Post, Role)
from models.common import PostAudience, RoleType


def recipients():
    """Apply the same tenant and course checks at publication, inbox read and email delivery."""
    def participant(table):
        return select(table.id).where(
            table.tenant_id == Post.tenant_id, table.course_id == Post.course_id,
            table.user_id == Membership.user_id).exists()

    owner = select(Course.id).where(Course.tenant_id == Post.tenant_id, Course.id == Post.course_id,
                                    Course.creator_id == Membership.user_id).exists()
    return (select(Post.tenant_id, Post.id, Post.course_id, Membership.user_id)
            .join(Membership, Membership.tenant_id == Post.tenant_id)
            .join(Role, Role.id == Membership.role_id)
            .where(or_(Post.audience_type == PostAudience.global_,
                       and_(Role.name == RoleType.student, participant(CourseEnrollment)),
                       and_(Role.name == RoleType.teacher, or_(owner, participant(CourseEditor))))))


def visible_post():
    return recipients().where(
        Post.tenant_id == Notification.tenant_id, Post.id == Notification.entity_id,
        Post.course_id.is_not_distinct_from(Notification.course_id),
        Membership.user_id == Notification.user_id).correlate(Notification).exists()


async def enqueue_post(db, post):
    s = NotificationSetting
    enabled = func.coalesce(s.in_app, True)
    rows = (recipients().where(Post.id == post.id, Post.tenant_id == db.info['tenant_id'],
                               Membership.user_id != Post.author_id)
            .outerjoin(s, and_(s.tenant_id == Post.tenant_id, s.user_id == Membership.user_id,
                               s.kind == 'new_post'))
            .where(or_(enabled, s.email))
            .add_columns(literal('new_post'), literal(''), enabled, case((s.email, func.now()))))
    await db.execute(insert(Notification).from_select(
        ['tenant_id', 'entity_id', 'course_id', 'user_id', 'kind', 'event_key', 'in_app', 'email_due'],
        rows).on_conflict_do_nothing())

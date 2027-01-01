from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from helpers.notifications.messages import MESSAGES
from helpers.notifications.posts import visible_post
from models import Course, Notification, NotificationSetting
from schemas.notifications.notifications import Channels, Kind


def audience(db, user):
    return (Notification.tenant_id == db.info['tenant_id'],
            Notification.user_id == user.id, Notification.in_app.is_(True),
            or_(Notification.kind != 'new_post', visible_post()))


async def unread(db, user):
    return await db.scalar(select(func.count()).select_from(Notification).where(
        *audience(db, user), Notification.read_at.is_(None)))


def reminder_time(notice):
    if notice.kind in ('session_reminder', 'test_deadline', 'homework_deadline'):
        return datetime.fromtimestamp(float(notice.event_key), timezone.utc)
    return None


async def inbox(db, user, before_id, limit, only_unread, kind):
    query = select(Notification, Course.title).outerjoin(Course, Course.id == Notification.course_id).where(
        *audience(db, user), or_(Notification.course_id.is_(None), Course.tenant_id == db.info['tenant_id']))
    if before_id:
        query = query.where(Notification.id < before_id)
    if only_unread:
        query = query.where(Notification.read_at.is_(None))
    if kind:
        query = query.where(Notification.kind == kind)
    rows = (await db.execute(query.order_by(Notification.id.desc()).limit(limit + 1))).all()
    items = [dict(id=n.id, kind=n.kind, message=MESSAGES[n.kind], course_id=n.course_id,
                  course_title=title, link=f'/feed/{n.entity_id}' if n.kind == 'new_post' else None,
                  entity_id=n.entity_id, due_at=reminder_time(n), created_at=n.created_at, read_at=n.read_at)
             for n, title in rows[:limit]]
    return dict(items=items, unread=await unread(db, user),
                next_before_id=items[-1]['id'] if len(rows) > limit else None)


async def mark_read(db, user, notice_id=None):
    query = update(Notification).where(*audience(db, user))
    if notice_id is None:
        query = query.where(Notification.read_at.is_(None))
    else:
        query = query.where(Notification.id == notice_id)
    result = await db.execute(query.values(read_at=func.coalesce(Notification.read_at, func.now())))
    if notice_id is not None and not result.rowcount:
        raise HTTPException(404, 'Уведомление не найдено')
    await db.commit()


async def settings(db, user):
    rows = await db.scalars(select(NotificationSetting).where(
        NotificationSetting.tenant_id == db.info['tenant_id'], NotificationSetting.user_id == user.id))
    values = {row.kind: Channels(in_app=row.in_app, email=row.email) for row in rows}
    return {kind: values.get(kind, Channels(in_app=True, email=False)) for kind in Kind}


async def set_channels(db, user, kind, channels):
    values = channels.model_dump()
    scope = dict(tenant_id=db.info['tenant_id'], user_id=user.id, kind=kind)
    await db.execute(insert(NotificationSetting).values(**scope, **values).on_conflict_do_update(
        index_elements=['tenant_id', 'user_id', 'kind'], set_=values))
    if not channels.email:
        await db.execute(update(Notification).filter_by(**scope).where(
            Notification.email_due.is_not(None)).values(email_due=None))
    await db.commit()
    return channels

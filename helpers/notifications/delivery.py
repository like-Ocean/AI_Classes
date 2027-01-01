import asyncio
import logging
from datetime import timedelta

from sqlalchemy import func, select, text

from core import email_service
from core.database import AsyncSessionLocal
from core.event_log import event
from core.time_utils import utcnow
from helpers.notifications.messages import MESSAGES
from helpers.notifications.posts import visible_post
from models import Membership, Notification, NotificationSetting, Tenant, User


UPCOMING = """
    WITH upcoming AS (
        SELECT 'session_reminder' AS kind, course_id, id, starts_at AS due
        FROM journal_sessions WHERE deleted_at IS NULL AND starts_at > now()
          AND starts_at <= now() + interval '1 hour'
        UNION ALL
        SELECT 'homework_deadline', course_id, id, deadline FROM homework_assignments
        WHERE active AND deadline > now() AND deadline <= now() + interval '24 hours'
        UNION ALL
        SELECT 'test_deadline', m.course_id, t.id, (t.rules->>'closes_at')::timestamptz
        FROM tests t JOIN modules m ON m.id=t.module_id JOIN materials a ON a.id=t.material_id
        WHERE t.active AND m.active AND a.active AND t.status='published'
          AND coalesce((t.rules->>'opens_at')::timestamptz,now()) <= now()
          AND (t.rules->>'closes_at')::timestamptz > now()
          AND (t.rules->>'closes_at')::timestamptz <= now() + interval '24 hours'
    )
    , eligible AS (
    SELECT e.tenant_id,e.course_id,e.user_id,u.kind,u.id,extract(epoch FROM u.due)::text AS token
    FROM upcoming u JOIN course_enrollments e ON e.course_id=u.course_id
    WHERE NOT (u.kind='test_deadline' AND EXISTS (
        SELECT FROM test_attempts t WHERE t.test_id=u.id AND t.user_id=e.user_id AND t.passed
    )) AND NOT (u.kind='homework_deadline' AND EXISTS (
        SELECT FROM homework_submissions h WHERE h.assignment_id=u.id AND h.student_id=e.user_id
          AND h.review_result IS DISTINCT FROM 'no_credit'
    ))
    )
"""

REMINDERS = text(UPCOMING + """
    SELECT enqueue_notice(tenant_id,course_id,user_id,kind,id,token)
    FROM eligible e WHERE NOT EXISTS (
        SELECT FROM notifications n WHERE n.tenant_id=e.tenant_id AND n.user_id=e.user_id
          AND n.kind=e.kind AND n.entity_id=e.id AND n.event_key=e.token
    )
    ORDER BY user_id,kind,id
""")

STILL_DUE = text(UPCOMING + """
    SELECT EXISTS (SELECT FROM eligible WHERE user_id=:recipient AND course_id=:course
                   AND kind=:kind AND id=:entity AND token=:token)
""")


async def schedule(db):
    # Use one transaction per organization with the same RLS role as the API.
    if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(37109, request_tenant())")):
        return
    await db.execute(text("""
        UPDATE test_attempts SET finished_at=deadline_at, score=0, passed=false
        WHERE id IN (SELECT id FROM test_attempts WHERE finished_at IS NULL AND deadline_at <= now()
                     ORDER BY id LIMIT 500 FOR UPDATE SKIP LOCKED)
    """))
    await db.execute(REMINDERS)


async def deliver_one(db):
    # Only lock the selected message. Other API processes can deliver the remaining mail.
    notice = await db.scalar(select(Notification).where(Notification.email_due <= func.now())
                             .order_by(Notification.email_due, Notification.id).limit(1)
                             .with_for_update(skip_locked=True))
    if notice is None:
        return False
    notice.email_due = None
    key = (notice.tenant_id, notice.user_id)
    setting = await db.get(NotificationSetting, (*key, notice.kind))
    if not setting or not setting.email or not await db.get(Membership, key):
        return True
    if notice.kind == 'new_post' and not await db.scalar(
            select(Notification.id).where(Notification.id == notice.id, visible_post())):
        return True
    if notice.kind in ('session_reminder', 'test_deadline', 'homework_deadline'):
        if not await db.scalar(STILL_DUE, dict(recipient=notice.user_id, course=notice.course_id,
                                               kind=notice.kind, entity=notice.entity_id, token=notice.event_key)):
            return True
    address = await db.scalar(select(User.email).where(User.id == notice.user_id))
    if not address:
        return True
    notice.attempts += 1
    try:
        await asyncio.to_thread(email_service._send_email_sync, address, 'Лотос — уведомление',
                                MESSAGES[notice.kind] + '. Подробности доступны после входа в Лотос.',
                                message_id=f'<lotos-{notice.tenant_id}-{notice.id}@notifications.local>')
        notice.sent_at = utcnow()
    except Exception as error:
        if notice.attempts < 5:
            notice.email_due = utcnow() + timedelta(minutes=2 ** (notice.attempts - 1))
        event('notification.send_failed', level=logging.WARNING, error=error, attempt=notice.attempts)
    return True


async def process_tenant(tenant_id, factory=AsyncSessionLocal):
    async with factory(info={'tenant_id': tenant_id}) as db:
        async with db.begin():
            await schedule(db)
        if not email_service._smtp_is_configured():
            return
        for _ in range(30):
            async with db.begin():
                if not await deliver_one(db):
                    break


async def run_notifications():
    while True:
        try:
            async with AsyncSessionLocal() as db:
                ids = list(await db.scalars(select(Tenant.id)))
            for tenant_id in ids:
                try:
                    await process_tenant(tenant_id)
                except Exception as error:
                    event('notification.tenant_failed', level=logging.ERROR, error=error)
        except Exception as error:
            event('notification.poll_failed', level=logging.ERROR, error=error)
        await asyncio.sleep(60)

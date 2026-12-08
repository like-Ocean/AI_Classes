from datetime import datetime
from math import ceil
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from sqlalchemy import func, select
from core.time_utils import utcnow
from models import JournalHistory, JournalSession


SESSION_FIELDS = ('id', 'course_id', 'topic', 'starts_at', 'timezone', 'created_by', 'updated_by', 'created_at', 'updated_at', 'deleted_at')


ATTENDANCE_FIELDS = ('id', 'session_id', 'student_id', 'status', 'marked_by', 'marked_at')


GRADE_FIELDS = ('id', 'course_id', 'student_id', 'session_id', 'value', 'comment', 'updated_by', 'created_at', 'updated_at', 'deleted_at')


def snapshot(record, fields):
    return {key: value.isoformat() if isinstance(value := getattr(record, key), datetime) else value for key in fields}


def session_data(record):
    data = snapshot(record, SESSION_FIELDS)
    data['local_starts_at'] = record.starts_at.astimezone(ZoneInfo(record.timezone)).isoformat()
    return data


def audit(db, course_id, entity_type, record_id, action, actor, before, after):
    db.add(
        JournalHistory(
            course_id=course_id, entity_type=entity_type, record_id=record_id,
            action=action, actor_id=actor.id, changed_at=utcnow(), before=before, after=after
        )
    )


def student_data(user, enrolled=True):
    return {
        'student_id': user.id,
        'student_name': ' '.join(filter(None, (user.last_name, user.first_name, user.patronymic))),
        'is_enrolled': enrolled
    }


async def page_records(statement, db, page, page_size, convert):
    total = await db.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))
    records = (await db.scalars(statement.offset((page - 1) * page_size).limit(page_size))).all()
    return {
        'items': [convert(record) for record in records], 'total': total,
        'page': page, 'page_size': page_size, 'total_pages': ceil(total / page_size)
    }


def session_filter(course_id, starts_from=None, starts_before=None, include_deleted=False):
    if starts_from and starts_before and starts_from >= starts_before:
        raise HTTPException(422, 'starts_from must be earlier than starts_before')
    conditions = [JournalSession.course_id == course_id]
    if not include_deleted:
        conditions.append(JournalSession.deleted_at.is_(None))
    if starts_from:
        conditions.append(JournalSession.starts_at >= starts_from)
    if starts_before:
        conditions.append(JournalSession.starts_at < starts_before)
    return conditions

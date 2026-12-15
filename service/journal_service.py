from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.time_utils import utcnow
from helpers.journal.journal_helper import (
    SESSION_FIELDS, ATTENDANCE_FIELDS, GRADE_FIELDS, snapshot, session_data,
    audit, student_data, page_records, session_filter
)
from helpers.journal.csv_helper import render_csv
from models import CourseEnrollment, JournalAttendance, JournalGrade, JournalHistory, JournalSession, Role, User
from models.common import RoleType
from schemas.journal.journal import SessionCreate
from helpers.journal.time_helper import normalize_session_time
from service.course_service import check_course_access


async def staff(course_id, user, db):
    role = await db.scalar(select(Role.name).where(Role.id == user.active_role_id))
    if role not in (RoleType.teacher, RoleType.admin):
        raise HTTPException(403, 'Journal is available only to course staff')
    return await check_course_access(course_id, user, db, allow_admin=True)


async def session_record(course_id, session_id, db, *, lock=False, include_deleted=False):
    statement = select(JournalSession).where(JournalSession.id == session_id, JournalSession.course_id == course_id)
    if not include_deleted:
        statement = statement.where(JournalSession.deleted_at.is_(None))
    if lock:
        statement = statement.with_for_update()
    record = await db.scalar(statement)
    if record is None:
        raise HTTPException(404, 'Session not found in this course')
    return record


async def roster(course_id, db, *, lock=False):
    statement = (
        select(User).join(CourseEnrollment, CourseEnrollment.user_id == User.id)
            .join(Role, Role.id == func.effective_tenant_role(User.id, User.role_id))
            .where(CourseEnrollment.course_id == course_id, Role.name == RoleType.student)
            .order_by(User.id)
        )
    if lock:
        statement = statement.with_for_update(of=CourseEnrollment)
    return list((await db.scalars(statement)).all())


async def require_student(course_id, student_id, db):
    record = await db.scalar(
        select(CourseEnrollment.id).join(User, User.id == CourseEnrollment.user_id)
            .join(Role, Role.id == func.effective_tenant_role(User.id, User.role_id))
            .where(CourseEnrollment.course_id == course_id, CourseEnrollment.user_id == student_id,
            Role.name == RoleType.student).with_for_update(of=CourseEnrollment)
        )
    if record is None:
        raise HTTPException(422, 'Student must be enrolled in this course')


async def list_sessions(course_id, user, db, page, page_size, starts_from, starts_before, include_deleted):
    await staff(course_id, user, db)
    statement = (
        select(JournalSession).where(
            *session_filter(course_id, starts_from, starts_before, include_deleted)
        )
        .order_by(JournalSession.starts_at, JournalSession.id)
    )
    return await page_records(statement, db, page, page_size, session_data)


async def create_session(course_id, data, user, db):
    await staff(course_id, user, db)
    record = JournalSession(
        course_id=course_id, topic=data.topic,
        starts_at=normalize_session_time(data.starts_at, data.timezone), timezone=data.timezone,
        created_by=user.id, updated_by=user.id, created_at=utcnow(), updated_at=utcnow()
    )
    db.add(record)
    await db.flush()
    audit(db, course_id, 'session', record.id, 'create', user, None, snapshot(record, SESSION_FIELDS))
    await db.commit()
    return session_data(record)


async def update_session(course_id, session_id, data, user, db, *, remove=False):
    await staff(course_id, user, db)
    record = await session_record(course_id, session_id, db, lock=True)
    before = snapshot(record, SESSION_FIELDS)
    if remove:
        record.deleted_at = utcnow()
    else:
        changes = data.model_dump(exclude_unset=True)
        try:
            merged = SessionCreate(
                topic=changes.get(
                    'topic', record.topic), starts_at=changes.get('starts_at', record.starts_at),
                timezone=changes.get('timezone', record.timezone))
        except ValueError:
            raise HTTPException(422, 'Invalid session time, topic or timezone') from None
        record.topic = merged.topic
        record.starts_at = normalize_session_time(merged.starts_at, merged.timezone)
        record.timezone = merged.timezone
    record.updated_by, record.updated_at = user.id, utcnow()
    audit(db, course_id, 'session', record.id, 'delete' if remove else 'update', user, before, snapshot(record, SESSION_FIELDS))
    await db.commit()
    return session_data(record)


async def attendance_report(course_id, session_id, user, db, page, page_size):
    await staff(course_id, user, db)
    lesson = await session_record(course_id, session_id, db, include_deleted=True)
    current_ids = {student.id for student in await roster(course_id, db)}
    marked_ids = select(JournalAttendance.student_id).where(JournalAttendance.session_id == session_id)
    student_query = select(User).where(or_(User.id.in_(current_ids), User.id.in_(marked_ids))).order_by(User.last_name, User.first_name, User.id)
    result = await page_records(student_query, db, page, page_size, lambda student: student_data(student, student.id in current_ids))
    ids = [row['student_id'] for row in result['items']]
    marks = {mark.student_id: mark for mark in (await db.scalars(select(JournalAttendance).where(
        JournalAttendance.session_id == session_id, JournalAttendance.student_id.in_(ids)))).all()}
    for row in result['items']:
        mark = marks.get(row['student_id'])
        row.update(status=mark.status if mark else None, attendance_id=mark.id if mark else None,
                   marked_by=mark.marked_by if mark else None, marked_at=mark.marked_at if mark else None)
    return {**result, 'session': session_data(lesson)}


async def mark_attendance(course_id, session_id, data, user, db):
    await staff(course_id, user, db)
    await session_record(course_id, session_id, db, lock=True)
    students = {student.id for student in await roster(course_id, db, lock=True)}
    if any(entry.student_id not in students for entry in data.entries):
        raise HTTPException(422, 'Every student must be enrolled in this course')
    desired = {student_id: data.all_students_status for student_id in students} if data.all_students_status else {}
    desired.update({entry.student_id: entry.status for entry in data.entries})
    marks = {mark.student_id: mark for mark in (await db.scalars(select(JournalAttendance).where(
        JournalAttendance.session_id == session_id, JournalAttendance.student_id.in_(desired)))).all()}
    changed = 0
    for student_id, status in sorted(desired.items()):
        record = marks.get(student_id)
        if record is not None and record.status == status:
            continue
        before = snapshot(record, ATTENDANCE_FIELDS) if record else None
        if record is None:
            record = JournalAttendance(session_id=session_id, student_id=student_id)
            db.add(record)
        record.status, record.marked_by, record.marked_at = status, user.id, utcnow()
        await db.flush()
        audit(
            db, course_id, 'attendance', record.id, 'create' if before is None else 'update', user,
            before, snapshot(record, ATTENDANCE_FIELDS)
        )
        changed += 1
    await db.commit()
    return {'session_id': session_id, 'changed_count': changed}


async def clear_attendance(course_id, session_id, student_id, user, db):
    await staff(course_id, user, db)
    await session_record(course_id, session_id, db, lock=True)
    record = await db.scalar(
        select(JournalAttendance).where(
            JournalAttendance.session_id == session_id, JournalAttendance.student_id == student_id)
        )
    if record is None:
        raise HTTPException(404, 'Attendance record not found')
    audit(db, course_id, 'attendance', record.id, 'delete', user, snapshot(record, ATTENDANCE_FIELDS), None)
    await db.delete(record)
    await db.commit()
    return {'message': 'Attendance cleared'}


async def list_grades(course_id, user, db, page, page_size, student_id=None, session_id=None):
    await staff(course_id, user, db)
    conditions = [JournalGrade.course_id == course_id, JournalGrade.deleted_at.is_(None)]
    if student_id is not None:
        conditions.append(JournalGrade.student_id == student_id)
    if session_id is not None:
        conditions.append(JournalGrade.session_id == session_id)
    return await page_records(
        select(JournalGrade).where(*conditions).order_by(JournalGrade.created_at, JournalGrade.id),
        db, page, page_size, lambda record: snapshot(record, GRADE_FIELDS)
    )


async def create_grade(course_id, data, user, db):
    await staff(course_id, user, db)
    if data.session_id is not None:
        await session_record(course_id, data.session_id, db, lock=True)
    await require_student(course_id, data.student_id, db)
    record = JournalGrade(
        course_id=course_id, **data.model_dump(), updated_by=user.id,
        created_at=utcnow(), updated_at=utcnow()
    )
    db.add(record)
    await db.flush()
    audit(db, course_id, 'grade', record.id, 'create', user, None, snapshot(record, GRADE_FIELDS))
    await db.commit()
    return snapshot(record, GRADE_FIELDS)


async def update_grade(course_id, grade_id, data, user, db, *, remove=False):
    await staff(course_id, user, db)
    if not remove and 'session_id' in data.model_fields_set and data.session_id is not None:
        await session_record(course_id, data.session_id, db, lock=True)
    record = await db.scalar(select(JournalGrade).where(JournalGrade.id == grade_id,
        JournalGrade.course_id == course_id, JournalGrade.deleted_at.is_(None)).with_for_update())
    if record is None:
        raise HTTPException(404, 'Grade not found in this course')
    before = snapshot(record, GRADE_FIELDS)
    if remove:
        record.deleted_at = utcnow()
    else:
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(record, key, value)
    record.updated_by, record.updated_at = user.id, utcnow()
    audit(db, course_id, 'grade', record.id, 'delete' if remove else 'update', user, before, snapshot(record, GRADE_FIELDS))
    await db.commit()
    return snapshot(record, GRADE_FIELDS)


async def list_history(course_id, user, db, page, page_size, entity_type=None, record_id=None):
    await staff(course_id, user, db)
    statement = select(JournalHistory).where(JournalHistory.course_id == course_id)
    if entity_type:
        statement = statement.where(JournalHistory.entity_type == entity_type)
    if record_id is not None:
        statement = statement.where(JournalHistory.record_id == record_id)
    return await page_records(
        statement.order_by(JournalHistory.id.desc()), db, page, page_size,
        lambda row: snapshot(row,(
            'id', 'course_id', 'entity_type', 'record_id', 'action',
            'actor_id', 'changed_at', 'before', 'after'
        ))
    )


async def list_students(course_id, user, db, page, page_size):
    await staff(course_id, user, db)
    statement = (
        select(User).join(CourseEnrollment, CourseEnrollment.user_id == User.id)
        .join(Role, Role.id == func.effective_tenant_role(User.id, User.role_id))
        .where(CourseEnrollment.course_id == course_id, Role.name == RoleType.student)
        .order_by(User.last_name, User.first_name, User.id)
    )
    return await page_records(statement, db, page, page_size, student_data)


async def export_csv(course_id, kind, user, db):
    await staff(course_id, user, db)
    limit = 10000
    if kind == 'sessions':
        records = (
            await db.scalars(
                select(JournalSession).where(JournalSession.course_id == course_id)
                .order_by(JournalSession.starts_at, JournalSession.id).limit(limit + 1)
            )
        ).all()
        rows = [session_data(record) for record in records]
        columns = (*SESSION_FIELDS, 'local_starts_at')
    elif kind == 'attendance':
        records = (
            await db.execute(select(JournalAttendance, JournalSession, User)
            .join(JournalSession, JournalSession.id == JournalAttendance.session_id)
            .join(User, User.id == JournalAttendance.student_id)
            .where(JournalSession.course_id == course_id)
            .order_by(JournalSession.starts_at, JournalAttendance.student_id).limit(limit + 1))
        ).all()
        rows = [
            {**snapshot(mark, ATTENDANCE_FIELDS), 'student_name': student_data(student)['student_name'],
            'topic': session.topic, 'starts_at_utc': session.starts_at.isoformat(),
            'local_starts_at': session_data(session)['local_starts_at'], 'timezone': session.timezone,
            'session_deleted': session.deleted_at is not None} for mark, session, student in records
        ]
        columns = (*ATTENDANCE_FIELDS, 'student_name', 'topic', 'starts_at_utc', 'local_starts_at', 'timezone', 'session_deleted')
    else:
        records = (
            await db.execute(select(JournalGrade, User, JournalSession)
            .join(User, User.id == JournalGrade.student_id)
            .outerjoin(JournalSession, JournalSession.id == JournalGrade.session_id)
            .where(JournalGrade.course_id == course_id, JournalGrade.deleted_at.is_(None))
            .order_by(JournalGrade.student_id, JournalGrade.id).limit(limit + 1))
        ).all()
        rows = [
            {**snapshot(grade, GRADE_FIELDS), 'student_name': student_data(student)['student_name'],
            'topic': session.topic if session else '', 'session_deleted': session.deleted_at is not None if session else False}
            for grade, student, session in records
        ]
        columns = (*GRADE_FIELDS, 'student_name', 'topic', 'session_deleted')
    if len(rows) > limit:
        raise HTTPException(413, 'CSV export is limited to 10000 rows')

    return render_csv(columns, rows)

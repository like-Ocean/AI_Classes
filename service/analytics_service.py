from fastapi import HTTPException
from sqlalchemy import text

from helpers.analytics import queries
from helpers.analytics.activity import ZONE
from helpers.subscriptions.entitlement_helper import effective_subscription
from helpers.subscriptions.storage_helper import organization_usage

PERIODS = {'day': 30, 'week': 12, 'month': 12}


def percentage(courses, numerator, denominator):
    total = sum(c[denominator] for c in courses)
    return round(100 * sum(c[numerator] for c in courses) / total, 2) if total else None


async def rows(db, params, sql):
    return (await db.execute(text(queries.SCOPE + sql), params)).mappings().all()


async def academic(db, user, course_id, bucket, role):
    params = dict(
        tenant=db.info['tenant_id'], actor=user.id, course=course_id, role=role,
        bucket=bucket, step=f'1 {bucket}', back=PERIODS[bucket]-1, zone=ZONE.key
    )
    courses = await rows(db, params, queries.COURSES)
    if course_id is not None and not courses:
        raise HTTPException(404, 'Курс не найден')
    summary, = await rows(db, params, queries.SUMMARY)
    return params, dict(
        **summary, courses=courses, bucket=bucket, timezone=ZONE.key,
        timeline=await rows(db, params, queries.TIMELINE),
        progress_percent=percentage(courses, 'completed_materials', 'assigned_materials')
    )


async def teacher_dashboard(db, user, course_id, bucket):
    params, dashboard = await academic(db, user, course_id, bucket, 'teacher')
    dashboard['groups'] = await rows(db, params, queries.GROUPS)
    behind = await rows(db, params, queries.BEHIND)
    dashboard.update(behind=behind, behind_count=behind[0]['total'] if behind else 0)
    queue = await rows(db, params, queries.WORK_QUEUE)
    for state in ('pending', 'overdue'):
        items = [item for item in queue if item['state'] == state]
        dashboard[state] = items
        dashboard[state + '_count'] = items[0]['total'] if items else 0
    dashboard['possible_stops'] = await rows(db, params, queries.STOPS)
    bins = {r['bin']: r['n'] for r in await rows(db, params, queries.DISTRIBUTION)}
    dashboard['grade_distribution'] = [
        dict(low=i*10, high=i*10+9 if i < 9 else 100, count=bins.get(i, 0)) for i in range(10)]
    return dashboard


async def student_dashboard(db, user, course_id, bucket):
    params, dashboard = await academic(db, user, course_id, bucket, 'student')
    tasks = await rows(db, params, queries.STUDENT_TASKS)
    dashboard['deadlines'] = [item for item in tasks if not item['debt']][:20]
    dashboard['debts'] = [item for item in tasks if item['debt']]
    dashboard['upcoming_sessions'] = await rows(db, params, queries.SESSIONS)
    dashboard['topics'] = await rows(db, params, queries.TOPICS)
    return dashboard


async def organization_dashboard(db, user):
    tenant = db.info['tenant_id']
    params = dict(tenant=tenant, actor=user.id, course=None, role='organization')
    courses = await rows(db, params, queries.COURSES)
    counts = (await db.execute(text(queries.ORGANIZATION), params)).mappings().one()
    usage = (await db.execute(text(queries.AI_USAGE), params)).mappings().one()
    _, organization, plan, status = await effective_subscription(tenant, db)
    return dict(
        **counts, tenant_id=tenant, published_courses=len(courses), popular_courses=courses,
        completion_percent=percentage(courses, 'finished', 'enrolled'), ai_usage=usage,
        plan=organization.plan, effective_plan=plan.name, subscription_status=status,
        features=dict(lecture_summaries=plan.lecture_summaries, theme_versions=plan.theme_versions),
        storage=await organization_usage(tenant, db, plan=plan)
    )

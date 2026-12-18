from fastapi import HTTPException
from sqlalchemy import func, select
from models import Plan, Subscription, Tenant


async def effective_subscription(tenant_id, db, *, lock=False):
    query = select(Tenant).where(Tenant.id == tenant_id).execution_options(populate_existing=True)
    if lock:
        query = query.with_for_update(read=True)
    tenant = await db.scalar(query)
    if tenant is None:
        raise HTTPException(404, 'Organization not found')
    subscription = await db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id)
                                    .execution_options(populate_existing=True))
    if subscription is None:
        raise HTTPException(503, 'Organization subscription is not initialized')
    now = await db.scalar(select(func.clock_timestamp()))
    if subscription.status == 'suspended':
        status = 'suspended'
    elif now < subscription.starts_at:
        status = 'scheduled'
    elif subscription.ends_at and now >= subscription.ends_at:
        status = 'expired'
    else:
        status = 'active'
    name = tenant.plan if status == 'active' else 'Default'
    plan = await db.get(Plan, name)
    return subscription, tenant, plan, status


async def require_feature(db, feature, *, tenant_id=None):
    if feature not in ('lecture_summaries', 'theme_versions'):
        raise ValueError('Unknown subscription feature')
    tenant_id = tenant_id if tenant_id is not None else db.info.get('tenant_id', 1)
    _, _, plan, _ = await effective_subscription(tenant_id, db, lock=True)
    if not getattr(plan, feature):
        raise HTTPException(403, {'code': 'feature_unavailable', 'feature': feature, 'plan': plan.name})

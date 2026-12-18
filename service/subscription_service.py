from sqlalchemy import select
from fastapi import HTTPException
from helpers.subscriptions.entitlement_helper import effective_subscription
from helpers.subscriptions.storage_helper import organization_usage
from models import Subscription, Tenant


async def get_subscription(tenant_id, db):
    subscription, tenant, plan, status = await effective_subscription(tenant_id, db, lock=True)
    return {'tenant_id': tenant_id, 'revision': subscription.revision, 'plan': tenant.plan,
            'effective_plan': plan.name, 'status': status, 'starts_at': subscription.starts_at,
            'ends_at': subscription.ends_at, 'updated_at': subscription.updated_at,
            'updated_by': subscription.updated_by,
            'features': {'lecture_summaries': plan.lecture_summaries, 'theme_versions': plan.theme_versions},
            'storage': await organization_usage(tenant_id, db, plan=plan)}


async def update_subscription(tenant_id, data, admin, db):
    from sqlalchemy import func
    tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise HTTPException(404, 'Organization not found')
    subscription = await db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id)
                                    .execution_options(populate_existing=True))
    if subscription is None:
        raise HTTPException(503, 'Organization subscription is not initialized')
    if subscription.revision != data.expected_revision:
        raise HTTPException(409, 'Subscription changed; reload before updating')
    starts_at = data.starts_at if data.starts_at is not None else subscription.starts_at
    if data.ends_at is not None and data.ends_at <= starts_at:
        raise HTTPException(422, 'ends_at must be later than starts_at')
    tenant.plan = data.plan
    subscription.status, subscription.starts_at, subscription.ends_at = data.status, starts_at, data.ends_at
    subscription.revision += 1
    subscription.updated_by = admin.id
    subscription.updated_at = await db.scalar(select(func.clock_timestamp()))
    await db.commit()
    return await get_subscription(tenant_id, db)

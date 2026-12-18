from sqlalchemy import select, text
from models import Tenant
from .entitlement_helper import effective_subscription


async def organization_usage(tenant_id, db, *, plan=None):
    if plan is None:
        _, _, plan, _ = await effective_subscription(tenant_id, db)
    used, reserved = (await db.execute(text('SELECT * FROM organization_storage(:tenant)'),
                                      {'tenant': tenant_id})).one()
    used, reserved = int(used), int(reserved)
    limit = plan.storage_limit_bytes
    return {'limit_bytes': limit, 'used_bytes': used, 'reserved_bytes': reserved,
            'available_bytes': max(0, limit-used-reserved), 'over_quota': used+reserved > limit}


async def require_organization_capacity(tenant_id, size, db):
    from fastapi import HTTPException
    await db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update(key_share=True))
    usage = await organization_usage(tenant_id, db)
    if size > usage['available_bytes'] or usage['over_quota']:
        raise HTTPException(413, {'code': 'organization_quota_exceeded',
                                 'message': 'Organization storage quota exceeded', **usage})

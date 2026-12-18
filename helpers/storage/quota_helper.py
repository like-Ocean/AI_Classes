from fastapi import HTTPException
from sqlalchemy import select, text

from models import User
from helpers.subscriptions.storage_helper import require_organization_capacity


async def quota_usage(user_id, db, config):
    used, reserved = (await db.execute(text("SELECT * FROM storage_totals(:account)"), {'account': user_id})).one()
    used, reserved = int(used), int(reserved)
    limit = config.STORAGE_USER_QUOTA_BYTES
    return {'limit_bytes': limit, 'used_bytes': used, 'reserved_bytes': reserved,
            'available_bytes': max(0, limit - used - reserved), 'over_quota': used + reserved > limit}


async def require_capacity(user_id, size, db, config):
    await db.scalar(select(User).where(User.id == user_id).with_for_update(key_share=True))
    usage = await quota_usage(user_id, db, config)
    if size > usage['available_bytes'] or usage['over_quota']:
        raise HTTPException(413, {'code': 'storage_quota_exceeded', 'message': 'Storage quota exceeded', **usage})
    await require_organization_capacity(db.info.get('tenant_id', 1), size, db)

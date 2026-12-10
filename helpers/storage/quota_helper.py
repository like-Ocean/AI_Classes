from fastapi import HTTPException
from sqlalchemy import func, select

from models import File, UploadSession, User


async def quota_usage(user_id, db, config):
    files = select(func.coalesce(func.sum(File.file_size), 0)).where(File.uploaded_by == user_id).scalar_subquery()
    reserved = select(func.coalesce(func.sum(UploadSession.total_bytes), 0)).where(
        UploadSession.created_by == user_id, UploadSession.status != 'completed',
        UploadSession.cleaned_at.is_(None)).scalar_subquery()
    used, reserved = (await db.execute(select(files, reserved))).one()
    used, reserved = int(used), int(reserved)
    limit = config.STORAGE_USER_QUOTA_BYTES
    return {'limit_bytes': limit, 'used_bytes': used, 'reserved_bytes': reserved,
            'available_bytes': max(0, limit - used - reserved), 'over_quota': used + reserved > limit}


async def require_capacity(user_id, size, db, config):
    await db.scalar(select(User).where(User.id == user_id).with_for_update(key_share=True))
    usage = await quota_usage(user_id, db, config)
    if size > usage['available_bytes'] or usage['over_quota']:
        raise HTTPException(413, {'code': 'storage_quota_exceeded', 'message': 'Storage quota exceeded', **usage})

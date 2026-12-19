from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_user
from models import User
from schemas.notifications.notifications import Channels, Inbox, Kind, Unread
from service import notification_service as service

router = APIRouter(prefix='/notifications', tags=['Уведомления'])
CurrentUser = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


@router.get('', response_model=Inbox)
async def list_notifications(user: CurrentUser, db: Database, before_id: int | None = Query(None, gt=0),
                             limit: int = Query(30, ge=1, le=100), only_unread: bool = False,
                             kind: Kind | None = None):
    return await service.inbox(db, user, before_id, limit, only_unread, kind)


@router.get('/unread-count', response_model=Unread)
async def unread_count(user: CurrentUser, db: Database):
    return {'unread': await service.unread(db, user)}


@router.post('/read-all', status_code=204)
async def read_all(user: CurrentUser, db: Database):
    await service.mark_read(db, user)


@router.post('/{notification_id}/read', status_code=204)
async def read_notification(notification_id: int, user: CurrentUser, db: Database):
    await service.mark_read(db, user, notification_id)


@router.get('/settings', response_model=dict[Kind, Channels])
async def notification_settings(user: CurrentUser, db: Database):
    return await service.settings(db, user)


@router.put('/settings/{kind}', response_model=Channels)
async def set_channels(kind: Kind, channels: Channels, user: CurrentUser, db: Database):
    return await service.set_channels(db, user, kind, channels)

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_admin, get_current_user
from models import User
from schemas.subscriptions.subscription import SubscriptionResponse, SubscriptionUpdate
from service import subscription_service

router = APIRouter(tags=['Subscriptions'])


@router.get('/organization/subscription', response_model=SubscriptionResponse)
async def current_subscription(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await subscription_service.get_subscription(db.info['tenant_id'], db)


@router.get('/admin/tenants/{tenant_id}/subscription', response_model=SubscriptionResponse)
async def organization_subscription(
    tenant_id: int, admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    return await subscription_service.get_subscription(tenant_id, db)


@router.put('/admin/tenants/{tenant_id}/subscription', response_model=SubscriptionResponse)
async def update_subscription(
    tenant_id: int, data: SubscriptionUpdate, admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    return await subscription_service.update_subscription(tenant_id, data, admin, db)

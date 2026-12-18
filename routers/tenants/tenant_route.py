from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_admin
from service import tenant_service
from models import User
from schemas.tenants.tenant import (
    DomainInput, MemberInput, MembershipResponse, OrganizationResponse,
    PlanInput, TenantInput, TenantResponse
)

router = APIRouter(tags=['Organizations'])
admin = APIRouter(prefix='/admin/tenants', dependencies=[Depends(get_current_admin)])


@router.get('/organization', response_model=OrganizationResponse)
async def organization(db: AsyncSession = Depends(get_db)):
    return await tenant_service.organization(db)


@admin.post('', status_code=201, response_model=TenantResponse)
async def create(data: TenantInput, db: AsyncSession = Depends(get_db)):
    return await tenant_service.create(data, db)


@admin.post('/{tenant_id}/domains', status_code=201, response_model=DomainInput)
async def register_domain(tenant_id: int, data: DomainInput, db: AsyncSession = Depends(get_db)):
    return await tenant_service.register_domain(tenant_id, data, db)


@admin.put('/{tenant_id}/plan', response_model=PlanInput)
async def assign_plan(
    tenant_id: int, data: PlanInput, admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    return await tenant_service.assign_plan(tenant_id, data, db, admin_user)


@admin.put('/{tenant_id}/members/{user_id}', response_model=MembershipResponse)
async def assign_member(tenant_id: int, user_id: int, data: MemberInput, db: AsyncSession = Depends(get_db)):
    return await tenant_service.assign_member(tenant_id, user_id, data, db)


router.include_router(admin)

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from schemas.tenants.tenant import DomainInput, MemberInput, PlanInput, TenantInput
from models import Domain, Membership, Plan, Role, Tenant


async def find_tenant(tenant_id, db):
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(404, 'Organization not found')
    return tenant


async def add_domain(tenant_id, hostname, db):
    db.add(Domain(tenant_id=tenant_id, hostname=hostname))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, 'Domain already registered') from None


async def organization(db):
    tenant = await find_tenant(db.info['tenant_id'], db)
    plan = await db.get(Plan, tenant.plan)
    return {'id': tenant.id, 'name': tenant.name, 'plan': plan.name,
            'features': {'lecture_summaries': plan.lecture_summaries}}


async def create(data: TenantInput, db):
    tenant = Tenant(name=data.name)
    db.add(tenant)
    await db.flush()
    await add_domain(tenant.id, data.hostname, db)
    return {'id': tenant.id, 'name': tenant.name, 'plan': tenant.plan}


async def register_domain(tenant_id: int, data: DomainInput, db):
    await find_tenant(tenant_id, db)
    await add_domain(tenant_id, data.hostname, db)
    return {'hostname': data.hostname}


async def assign_plan(tenant_id: int, data: PlanInput, db):
    tenant = await find_tenant(tenant_id, db)
    tenant.plan = data.plan
    await db.commit()
    return {'plan': tenant.plan}


async def assign_member(tenant_id: int, user_id: int, data: MemberInput, db):
    await find_tenant(tenant_id, db)
    role = await db.scalar(select(Role.id).where(Role.name == data.role))
    statement = insert(Membership).values(tenant_id=tenant_id, user_id=user_id, role_id=role)
    try:
        await db.execute(statement.on_conflict_do_update(index_elements=['tenant_id', 'user_id'], set_={'role_id': role}))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(404, 'Account not found') from None
    return {'tenant_id': tenant_id, 'user_id': user_id, 'role': data.role}

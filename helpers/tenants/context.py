from .domain_helper import host_header
from fastapi import Depends, HTTPException, Request
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from core.database import get_db
from models.tenants import Domain


def apply_context(connection, tenant_id):
    connection.execute(text("SELECT set_config('lotos.tenant_id', :value, true)"), {'value': str(tenant_id)})
    connection.execute(text('SET LOCAL ROLE lotos_tenant_api'))


@event.listens_for(Session, 'after_begin')
def restore_tenant(session, transaction, connection):
    if 'tenant_id' in session.info:
        apply_context(connection, session.info['tenant_id'])


async def bind_tenant(request: Request, db=Depends(get_db)):
    path = request.url.path
    db.info['academic_history'] = (
        path.startswith('/api/teacher/') and '/submissions' in path
    ) or (request.method == 'GET' and path.startswith('/api/students/') and path.endswith('/submission'))
    values = request.headers.getlist('host')
    try:
        domain = host_header(values[0]) if len(values) == 1 else None
    except ValueError:
        domain = None
    if domain is None:
        raise HTTPException(400, 'Invalid Host')
    tenant_id = await db.scalar(select(Domain.tenant_id).where(Domain.hostname == domain))
    if tenant_id is None:
        raise HTTPException(404, 'Unknown organization domain')
    db.info['tenant_id'] = tenant_id
    await (await db.connection()).run_sync(apply_context, tenant_id)


async def require_summary(db):
    from helpers.subscriptions.entitlement_helper import require_feature
    await require_feature(db, 'lecture_summaries')

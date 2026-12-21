from zoneinfo import ZoneInfo

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy import func

from core.time_utils import utcnow
from models.analytics import AIGeneration, MaterialVisit

ZONE = ZoneInfo('Asia/Yekaterinburg')


async def record_visit(db, user_id, material_id):
    now = utcnow()
    statement = insert(MaterialVisit).values(
        tenant_id=db.info['tenant_id'], user_id=user_id, material_id=material_id,
        day=now.astimezone(ZONE).date(), last_visit=now)
    await db.execute(statement.on_conflict_do_update(
        index_elements=['tenant_id', 'user_id', 'material_id', 'day'],
        set_={'last_visit': func.greatest(MaterialVisit.last_visit, statement.excluded.last_visit)}))
    await db.commit()


def record_generation(db, kind):
    db.add(AIGeneration(tenant_id=db.info['tenant_id'], kind=kind))

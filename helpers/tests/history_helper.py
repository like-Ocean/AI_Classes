from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import Test, TestAttempt


HISTORY_CONFLICT = 'Нельзя удалить тест или его содержимое, пока есть попытки прохождения.'


async def require_no_attempts(db: AsyncSession, condition) -> None:
    # Starting an attempt locks the same row. Check in a second statement so
    # PostgreSQL sees any attempt committed while the lock was being acquired.
    ids = (await db.scalars(
        select(Test.__table__.c.id).where(condition).order_by(Test.id).with_for_update(of=Test)
    )).all()
    if ids and await db.scalar(select(TestAttempt.id).where(TestAttempt.test_id.in_(ids)).limit(1)) is not None:
        raise HTTPException(409, HISTORY_CONFLICT)

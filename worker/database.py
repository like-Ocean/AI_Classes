from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from core.config import settings


def worker_database():
    engine = create_async_engine(
        settings.DATABASE_URL, pool_size=settings.WORKER_CONCURRENCY * 2 + 2,
        max_overflow=0, pool_pre_ping=True, echo=False, hide_parameters=True,
        connect_args={'timeout': 5, 'command_timeout': 10},
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

import asyncio
import logging
import signal
import socket

from core.config import settings
from .database import worker_database
from .queue import PostgresQueue
from .runtime import Worker


async def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    engine, session_factory = worker_database()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    worker_id = settings.WORKER_ID or socket.gethostname()
    try:
        await Worker(PostgresQueue(session_factory, worker_id)).run(stop)
    finally:
        await engine.dispose()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass

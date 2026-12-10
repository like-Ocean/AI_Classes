import asyncio
from contextlib import asynccontextmanager
import fcntl
import os
from pathlib import Path


@asynccontextmanager
async def storage_guard(root, *, shared=True, wait=True):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(root / '.storage.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        while True:
            try:
                fcntl.flock(descriptor, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    yield False
                    return
                await asyncio.sleep(0.05)
        yield True
    finally:
        os.close(descriptor)

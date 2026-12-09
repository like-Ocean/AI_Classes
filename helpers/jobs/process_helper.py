import asyncio
import os
import signal


async def stop_process(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    waiting = asyncio.create_task(process.wait())
    try:
        await asyncio.shield(waiting)
    except asyncio.CancelledError:
        await waiting
        raise


async def start_process(*command, **kwargs):
    starting = asyncio.create_task(asyncio.create_subprocess_exec(*command, **kwargs))
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError:
        # Cancellation during spawn must not leave a detached recognizer running.
        process = await starting
        await stop_process(process)
        raise

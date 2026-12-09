import asyncio


async def run_blocking(function, *args):
    # Keep locks and work files alive until the thread really stops after cancellation.
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise

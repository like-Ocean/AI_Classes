import asyncio
import logging

from helpers.jobs.job_helper import LeaseLost, TaskError
from helpers.storage.lock_helper import storage_guard
from .handlers import HANDLERS
from .storage import enqueue_cleanup

logger = logging.getLogger(__name__)


class Worker:
    def __init__(self, queue, handlers=None):
        self.queue = queue
        self.config = queue.config
        self.handlers = HANDLERS if handlers is None else handlers
        self.heartbeat_interval = max(1, min(5, self.config.WORKER_LEASE_SECONDS / 3))

    async def _maintain_lease(self, claimed):
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            try:
                if not await self.queue.heartbeat(claimed):
                    raise LeaseLost()
            except Exception:
                raise LeaseLost() from None

    async def _record_failure(self, claimed, code, permanent=False):
        logger.warning('Job %s failed (%s)', claimed.id, code)
        try:
            await self.queue.fail(claimed, code, permanent=permanent)
        except Exception as error:
            logger.error('Could not record job %s failure (%s)', claimed.id, type(error).__name__)

    async def _perform(self, claimed, handler):
        if claimed.type in ('presentation.pdf', 'audio.transcribe', 'lecture.summary'):
            # Keep the artifact protected until its DB registration is confirmed.
            async with storage_guard(self.config.PROCESSED_DIR):
                result = await handler(claimed.payload, self.queue.session_factory, self.config)
                return await self.queue.finish(claimed, result)
        result = await handler(claimed.payload, self.queue.session_factory, self.config)
        return await self.queue.finish(claimed, result)

    async def execute(self, claimed):
        handler = self.handlers[claimed.type]
        timeout = (self.config.TRANSCRIPTION_TIMEOUT_SECONDS + 30 if claimed.type == 'audio.transcribe'
                   else self.config.SUMMARY_TIMEOUT_SECONDS if claimed.type == 'lecture.summary'
                   else self.config.WORKER_JOB_TIMEOUT)
        work = asyncio.create_task(asyncio.wait_for(
            self._perform(claimed, handler), timeout))
        heartbeat = asyncio.create_task(self._maintain_lease(claimed))
        try:
            done, _ = await asyncio.wait((work, heartbeat), return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                raise LeaseLost()
            if not work.result():
                raise LeaseLost()
            logger.info('Job %s completed', claimed.id)
        except LeaseLost:
            logger.warning('Job %s lost its lease; result discarded', claimed.id)
        except asyncio.CancelledError:
            work.cancel()
            await self._record_failure(claimed, 'worker_shutdown')
            raise
        except TimeoutError:
            await self._record_failure(claimed, 'timeout')
        except TaskError as error:
            await self._record_failure(claimed, error.code, error.permanent)
        except Exception:
            await self._record_failure(claimed, 'handler_error')
        finally:
            work.cancel()
            heartbeat.cancel()
            await asyncio.gather(work, heartbeat, return_exceptions=True)

    async def _pause(self, stop):
        try:
            await asyncio.wait_for(stop.wait(), self.config.WORKER_POLL_SECONDS)
        except TimeoutError:
            pass

    async def _slot(self, stop):
        while not stop.is_set():
            try:
                claimed = await self.queue.claim(tuple(self.handlers))
            except Exception as error:
                logger.error('Queue claim failed (%s)', type(error).__name__)
                await self._pause(stop)
                continue
            if claimed is None:
                await self._pause(stop)
            elif stop.is_set():
                await self._record_failure(claimed, 'worker_shutdown')
            else:
                await self.execute(claimed)

    async def _process_heartbeat(self, stop):
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), self.heartbeat_interval)
            except TimeoutError:
                try:
                    await self.queue.ping()
                except Exception as error:
                    logger.error('Worker heartbeat failed (%s)', type(error).__name__)

    async def _storage_schedule(self, stop):
        while not stop.is_set():
            try:
                await enqueue_cleanup(self.queue.session_factory, self.config)
            except Exception as error:
                logger.error('Storage cleanup scheduling failed (%s)', type(error).__name__)
            try:
                await asyncio.wait_for(stop.wait(), min(60, self.config.STORAGE_CLEANUP_INTERVAL_SECONDS))
            except TimeoutError:
                pass

    async def run(self, stop):
        await self.queue.ping(started=True)
        slots = [asyncio.create_task(self._slot(stop)) for _ in range(self.config.WORKER_CONCURRENCY)]
        process_heartbeat = asyncio.create_task(self._process_heartbeat(stop))
        maintenance = ([asyncio.create_task(self._storage_schedule(stop))]
                       if 'storage.cleanup' in self.handlers and self.config.STORAGE_CLEANUP_ENABLED else [])
        stopped = asyncio.create_task(stop.wait())
        unexpected_exit = False
        try:
            await asyncio.wait([stopped, process_heartbeat, *slots, *maintenance], return_when=asyncio.FIRST_COMPLETED)
            unexpected_exit = not stop.is_set()
        finally:
            stop.set()
            try:
                await asyncio.wait_for(asyncio.gather(*slots, return_exceptions=True), self.config.WORKER_SHUTDOWN_GRACE)
            except (TimeoutError, asyncio.CancelledError):
                for slot in slots:
                    slot.cancel()
                await asyncio.gather(*slots, return_exceptions=True)
            finally:
                process_heartbeat.cancel()
                stopped.cancel()
                for task in maintenance:
                    task.cancel()
                await asyncio.gather(process_heartbeat, stopped, *maintenance, return_exceptions=True)
                try:
                    await self.queue.ping(running=False)
                except Exception as error:
                    logger.error('Worker stop heartbeat failed (%s)', type(error).__name__)
        if unexpected_exit:
            raise RuntimeError('Worker loop terminated unexpectedly')

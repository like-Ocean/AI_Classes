from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from core.config import settings
from helpers.jobs.job_helper import ClaimedJob, ERROR_MESSAGES, LeaseLost, retry_delay
from models import Course, Module, File, Job, JobAttempt, Material, MaterialFile, PresentationArtifact, TranscriptionArtifact, WorkerHeartbeat, LectureSummaryArtifact
from helpers.transcriptions.material_helper import apply_transcript
from helpers.transcriptions.transcription_helper import TranscriptionDraft, transcription_result
from helpers.presentations.presentation_helper import PresentationDraft, artifact_result
from helpers.summaries.summary_helper import SummaryDraft, summary_result

# All worker instances share admission/recovery in a short transaction.
QUEUE_LOCK = 719202614


class PostgresQueue:
    def __init__(self, session_factory, worker_id, config=None):
        self.session_factory = session_factory
        self.worker_id = worker_id
        self.config = config if config is not None else settings

    async def _end_attempt(self, db, job, status, now, error_code=None):
        await db.execute(
            update(JobAttempt).where(
                JobAttempt.job_id == job.id, JobAttempt.number == job.attempts,
                JobAttempt.status == 'processing',
            ).values(status=status, finished_at=now, error_code=error_code,
                     duration_ms=func.extract('epoch', now - JobAttempt.started_at) * 1000)
        )

    async def _fail_record(self, db, job, now, code, permanent=False):
        code = code if code in ERROR_MESSAGES else 'handler_error'
        await self._end_attempt(db, job, 'failed', now, code)
        terminal = permanent or job.attempts >= job.max_attempts
        job.status = 'failed' if terminal else 'pending'
        job.finished_at = now if terminal else None
        job.available_at = now + timedelta(seconds=retry_delay(job.attempts, self.config.WORKER_RETRY_BASE_SECONDS))
        job.error_code, job.error = code, ERROR_MESSAGES[code]
        job.updated_at = now
        job.lease_token = job.lease_expires_at = None
        job.result = None
        if not terminal:
            job.started_at = None

    async def claim(self, supported_types):
        async with self.session_factory() as db:
            async with db.begin():
                await db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': QUEUE_LOCK})
                now = await db.scalar(select(func.clock_timestamp()))
                expired = (await db.scalars(
                    select(Job).where(Job.status == 'processing', Job.lease_expires_at <= now)
                    .order_by(Job.lease_expires_at).limit(100).with_for_update(skip_locked=True)
                )).all()
                for job in expired:
                    await self._fail_record(db, job, now, 'worker_lost')
                await db.flush()
                now = await db.scalar(select(func.clock_timestamp()))
                active = await db.scalar(select(func.count(Job.id)).where(
                    Job.status == 'processing', Job.lease_expires_at > now))
                if active >= self.config.WORKER_CONCURRENCY:
                    return None
                job = await db.scalar(
                    select(Job).where(Job.status == 'pending', Job.available_at <= now,
                                      Job.attempts < Job.max_attempts, Job.type.in_(supported_types))
                    .order_by(Job.available_at, Job.created_at, Job.id).limit(1).with_for_update(skip_locked=True)
                )
                if job is None:
                    return None
                now = await db.scalar(select(func.clock_timestamp()))
                job.status, job.attempts = 'processing', job.attempts + 1
                job.started_at = job.updated_at = job.heartbeat_at = now
                job.finished_at = None
                job.lease_token = uuid4()
                job.lease_expires_at = now + timedelta(seconds=self.config.WORKER_LEASE_SECONDS)
                job.error = job.error_code = None
                db.add(JobAttempt(job_id=job.id, number=job.attempts, worker_id=self.worker_id,
                                  status='processing', started_at=now))
                claimed = ClaimedJob(job.id, job.type, dict(job.payload), job.attempts, job.lease_token)
            return claimed

    @staticmethod
    def _owned(claimed):
        return (Job.id == claimed.id, Job.status == 'processing', Job.lease_token == claimed.token,
                Job.attempts == claimed.number,
                Job.lease_expires_at > func.clock_timestamp())

    async def heartbeat(self, claimed):
        async with self.session_factory() as db:
            result = await db.execute(update(Job).where(*self._owned(claimed)).values(
                heartbeat_at=func.clock_timestamp(),
                lease_expires_at=func.clock_timestamp() + timedelta(seconds=self.config.WORKER_LEASE_SECONDS),
                updated_at=func.clock_timestamp(),
            ))
            await db.commit()
            return result.rowcount == 1

    async def finish(self, claimed, result):
        if not isinstance(result, (dict, PresentationDraft, TranscriptionDraft, SummaryDraft)):
            raise ValueError('Handlers must return metadata objects')
        async with self.session_factory() as db:
            async with db.begin():
                materials = []
                if isinstance(result, TranscriptionDraft):
                    # Publication and media application share course -> material -> file -> job.
                    await db.scalars(select(Course).join(Module).join(Material).join(MaterialFile).where(
                        MaterialFile.file_id == result.source_file_id).order_by(Course.id)
                        .with_for_update(of=Course))
                    materials = (await db.scalars(select(Material).join(MaterialFile).where(
                        MaterialFile.file_id == result.source_file_id).order_by(Material.id)
                        .with_for_update(of=Material))).unique().all()
                if isinstance(result, (PresentationDraft, TranscriptionDraft)):
                    source = await db.scalar(select(File).where(File.id == result.source_file_id).with_for_update())
                    if source is None or (source.file_hash, source.file_size) != (result.source_hash, result.source_size):
                        return False
                if isinstance(result, SummaryDraft):
                    source = await db.scalar(select(File).where(File.id == result.source_file_id).with_for_update())
                    transcription = await db.scalar(select(TranscriptionArtifact).where(
                        TranscriptionArtifact.id == result.transcription_id).with_for_update())
                    if (source is None or transcription is None or transcription.source_file_id != source.id or
                        transcription.sha256 != result.transcription_sha256 or
                        (transcription.source_hash, transcription.source_size) != (source.file_hash, source.file_size)):
                        return False
                job = await db.scalar(select(Job).where(*self._owned(claimed)).with_for_update())
                if job is None:
                    return False
                now = await db.scalar(select(func.clock_timestamp()))
                if job.lease_expires_at <= now:
                    return False
                if isinstance(result, PresentationDraft):
                    if job.type != 'presentation.pdf' or job.payload != {
                        'file_id': result.source_file_id, 'expected_hash': result.source_hash,
                        'expected_size': result.source_size, 'converter_version': result.converter_version,
                    }:
                        raise ValueError('Presentation result does not match the task')
                    values = result.model_dump()
                    values['job_id'] = job.id
                    await db.execute(insert(PresentationArtifact).values(**values).on_conflict_do_update(
                        constraint='uq_presentation_source_version', set_=values))
                    result = artifact_result(result)
                if isinstance(result, TranscriptionDraft):
                    if job.type != 'audio.transcribe' or job.payload != {
                        'file_id': result.source_file_id, 'expected_hash': result.source_hash,
                        'expected_size': result.source_size, 'profile': result.profile,
                    }:
                        raise ValueError('Transcription result does not match the task')
                    values = result.model_dump()
                    values['job_id'] = job.id
                    await db.execute(insert(TranscriptionArtifact).values(**values).on_conflict_do_update(
                        constraint='uq_transcription_source_profile', set_=values))
                    for material in materials:
                        await apply_transcript(db, material, source.id, result, result.document)
                    result = transcription_result(result)
                if isinstance(result, SummaryDraft):
                    if job.type != 'lecture.summary' or job.payload != {
                        'file_id': result.source_file_id, 'transcription_id': str(result.transcription_id),
                        'transcription_sha256': result.transcription_sha256, 'profile': result.profile,
                    }:
                        raise ValueError('Summary result does not match the task')
                    values = result.model_dump()
                    values['job_id'] = job.id
                    await db.execute(insert(LectureSummaryArtifact).values(**values).on_conflict_do_update(
                        constraint='uq_summary_transcription_profile', set_=values))
                    result = summary_result(result)
                await db.flush()
                now = await db.scalar(select(func.clock_timestamp()))
                if job.lease_expires_at <= now:
                    raise LeaseLost()
                await self._end_attempt(db, job, 'done', now)
                job.status, job.result = 'done', result
                job.finished_at = job.updated_at = now
                job.lease_token = job.lease_expires_at = None
                job.error = job.error_code = None
            return True

    async def fail(self, claimed, code, *, permanent=False):
        async with self.session_factory() as db:
            async with db.begin():
                job = await db.scalar(select(Job).where(*self._owned(claimed)).with_for_update())
                if job is None:
                    return False
                now = await db.scalar(select(func.clock_timestamp()))
                if job.lease_expires_at <= now:
                    return False
                await self._fail_record(db, job, now, code, permanent)
            return True

    async def ping(self, *, started=False, running=True):
        async with self.session_factory() as db:
            now = await db.scalar(select(func.clock_timestamp()))
            values = dict(id=self.worker_id, concurrency=self.config.WORKER_CONCURRENCY,
                          is_running=running, started_at=now, last_seen_at=now)
            statement = insert(WorkerHeartbeat).values(**values)
            changes = {key: value for key, value in values.items() if key not in ('id', 'started_at')}
            if started:
                changes['started_at'] = now
            await db.execute(statement.on_conflict_do_update(index_elements=[WorkerHeartbeat.id], set_=changes))
            await db.commit()

from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class TaskPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job_type: ClassVar[str]

    def job_fields(self):
        return {'type': self.job_type, 'payload': self.model_dump(mode='json')}


class StorageCleanupPayload(TaskPayload):
    job_type = 'storage.cleanup'


class FileInspectPayload(TaskPayload):
    job_type = 'file.inspect'
    file_id: StrictInt = Field(gt=0)
    expected_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    expected_size: StrictInt = Field(ge=0)


class PresentationPayload(FileInspectPayload):
    job_type = 'presentation.pdf'
    converter_version: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_.-]+$')


class TranscriptionPayload(FileInspectPayload):
    job_type = 'audio.transcribe'
    profile: str = Field(pattern=r'^[a-f0-9]{64}$')


class SummaryPayload(TaskPayload):
    job_type = 'lecture.summary'
    file_id: StrictInt = Field(gt=0)
    transcription_id: UUID
    transcription_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    profile: str = Field(pattern=r'^[a-f0-9]{64}$')


class DocumentPayload(FileInspectPayload):
    job_type = 'document.extract'

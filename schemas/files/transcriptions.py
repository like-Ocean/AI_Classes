from typing import Literal
from uuid import UUID
from pydantic import BaseModel, computed_field
from helpers.transcriptions.transcription_helper import TranscriptionDocument


SubtitleFormat = Literal['srt', 'vtt']


class TranscriptionMetadataResponse(BaseModel):
    artifact_id: UUID
    file_id: int
    result_url: str
    summary_status_url: str
    srt_url: str
    vtt_url: str
    segment_count: int
    duration_seconds: float
    language: str
    profile: str


class TranscriptionStatusResponse(BaseModel):
    file_id: int
    task_id: UUID | None
    status: Literal['not_requested', 'pending', 'processing', 'done', 'failed']
    source_url: str
    error_code: str | None
    error: str | None
    result: TranscriptionMetadataResponse | None


class TranscriptionResultResponse(TranscriptionDocument):
    @computed_field
    @property
    def text(self) -> str:
        return super().text

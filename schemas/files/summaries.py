from typing import Literal
from uuid import UUID
from pydantic import BaseModel
from helpers.summaries.summary_helper import LectureSummaryDocument


class SummaryMetadataResponse(BaseModel):
    artifact_id: UUID
    file_id: int
    transcription_id: UUID
    profile: str
    chapter_count: int
    request_count: int
    provider: str
    model: str
    result_url: str


class SummaryStatusResponse(BaseModel):
    file_id: int
    transcription_id: UUID | None
    task_id: UUID | None
    status: Literal['not_requested', 'pending', 'processing', 'done', 'failed']
    error_code: str | None
    error: str | None
    result: SummaryMetadataResponse | None


class LectureSummaryResponse(LectureSummaryDocument):
    pass

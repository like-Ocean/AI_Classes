from typing import Literal
from uuid import UUID
from pydantic import BaseModel


class PresentationPDFResponse(BaseModel):
    artifact_id: UUID
    file_id: int
    pdf_url: str
    page_count: int
    size_bytes: int
    sha256: str
    converter_version: str


class PresentationStatusResponse(BaseModel):
    file_id: int
    task_id: UUID | None
    status: Literal['not_requested', 'pending', 'processing', 'done', 'failed']
    source_url: str
    error_code: str | None
    error: str | None
    result: PresentationPDFResponse | None

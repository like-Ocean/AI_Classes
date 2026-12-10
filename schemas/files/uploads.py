from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel
from .file import FileResponse


class UploadSessionResponse(BaseModel):
    session_id: UUID
    original_filename: str
    status: Literal['uploading', 'uploaded', 'completed', 'failed', 'expired', 'cancelled']
    uploaded_bytes: int
    total_bytes: int
    max_chunk_size: int
    expires_at: datetime | None
    error_code: str | None
    upload_url: str
    complete_url: str
    file: FileResponse | None

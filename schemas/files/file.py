from pathlib import Path
from helpers.documents.document_helper import EXTENSIONS
from pydantic import BaseModel, computed_field
from datetime import datetime
from typing import List
from schemas.common.base import ORMModel
from helpers.transcriptions.transcription_helper import is_media


class FileResponse(ORMModel):
    id: int
    filename: str
    original_filename: str
    file_url: str
    file_size: int
    mime_type: str
    uploaded_at: datetime

    @computed_field
    @property
    def document_status_url(self) -> str | None:
        if Path(self.original_filename).suffix.lower() in EXTENSIONS:
            return f"/api/files/{self.id}/document"
        return None

    @computed_field
    @property
    def presentation_status_url(self) -> str | None:
        if self.original_filename.lower().endswith(".pptx"):
            return f"/api/files/{self.id}/presentation"
        return None

    @computed_field
    @property
    def transcription_status_url(self) -> str | None:
        if is_media(self.original_filename):
            return f"/api/files/{self.id}/transcription"
        return None


class MaterialFileResponse(ORMModel):
    id: int
    material_id: int
    file: FileResponse


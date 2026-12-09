import hashlib
from pathlib import Path
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StrictInt


class PresentationPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file_id: StrictInt = Field(gt=0)
    expected_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    expected_size: StrictInt = Field(ge=0)
    converter_version: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_.-]+$')


class PresentationDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    id: UUID
    source_file_id: StrictInt = Field(gt=0)
    source_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    source_size: StrictInt = Field(ge=0)
    converter_version: str = Field(min_length=1, max_length=64)
    relative_path: str
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    size_bytes: StrictInt = Field(gt=0)
    page_count: StrictInt = Field(gt=0)


def presentation_key(file_id, source_hash, source_size, version):
    return f'presentation.pdf:{version}:{file_id}:{source_hash}:{source_size}'


def cache_name(payload):
    key = presentation_key(payload.file_id, payload.expected_hash, payload.expected_size, payload.converter_version)
    return hashlib.sha256(key.encode()).hexdigest()


def artifact_path(root, relative_path):
    root = Path(root).resolve()
    path = (root / relative_path).resolve()
    if not path.is_relative_to(root) or path.parent != root / 'artifacts' or path.suffix != '.pdf':
        raise ValueError('Invalid artifact path')
    return path


def artifact_available(artifact, root):
    try:
        return artifact_path(root, artifact.relative_path).stat().st_size == artifact.size_bytes
    except (ValueError, OSError):
        return False


def artifact_result(artifact):
    return {'artifact_id': str(artifact.id), 'file_id': artifact.source_file_id,
            'pdf_url': f'/api/files/{artifact.source_file_id}/presentation/pdf',
            'page_count': artifact.page_count, 'size_bytes': artifact.size_bytes,
            'sha256': artifact.sha256, 'converter_version': artifact.converter_version}

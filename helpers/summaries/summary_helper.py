import hashlib
import json
from pathlib import Path
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from AI.summary_schemas import SummarySection
from helpers.jobs.job_helper import TaskError
from helpers.transcriptions.transcription_helper import transcription_profile


def provider_model(config):
    return config.OPENROUTER_MODEL if config.AI_PROVIDER == 'openrouter' else config.TIMEWEB_MODEL


def summary_profile(config):
    endpoint = config.OPENROUTER_BASE_URL if config.AI_PROVIDER == 'openrouter' else config.TIMEWEB_FULL_BASE_URL
    parameters = {'version': config.SUMMARY_VERSION, 'provider': config.AI_PROVIDER,
                  'model': provider_model(config), 'endpoint': endpoint.rstrip('/'),
                  'language': config.SUMMARY_LANGUAGE, 'chunk_chars': config.SUMMARY_CHUNK_CHARS,
                  'reduce_chars': config.SUMMARY_REDUCE_CHARS, 'max_tokens': config.SUMMARY_RESPONSE_MAX_TOKENS,
                  'temperature': 0.2, 'transcription_profile': transcription_profile(config)}
    return hashlib.sha256(json.dumps(parameters, sort_keys=True).encode()).hexdigest()


def summary_key(transcription_id, transcription_sha256, profile):
    return f'lecture.summary:{transcription_id}:{transcription_sha256}:{profile}'


class SummaryPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file_id: StrictInt = Field(gt=0)
    transcription_id: UUID
    transcription_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    profile: str = Field(pattern=r'^[a-f0-9]{64}$')


class SummaryChunk(BaseModel):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)
    text: str


def split_transcription(document, config):
    if len(document.text) > config.SUMMARY_MAX_SOURCE_CHARS:
        raise TaskError('summary_limit', permanent=True)
    chunks, parts = [], []
    length, start, end = 0, 0.0, 0.0
    limit = config.SUMMARY_CHUNK_CHARS

    def finish():
        nonlocal parts, length
        if parts:
            chunks.append(SummaryChunk(start=start, end=end, text=' '.join(parts)))
            parts, length = [], 0
            if len(chunks) > config.SUMMARY_MAX_CHUNKS:
                raise TaskError('summary_limit', permanent=True)

    for segment in document.segments:
        text = segment.text.strip()
        while text:
            if length and length + 1 + len(text) > limit:
                finish()
            available = limit - length - bool(length)
            cut = min(len(text), available)
            if cut < len(text):
                space = text.rfind(' ', 0, cut + 1)
                if space > 0:
                    cut = space
            piece, text = text[:cut].strip(), text[cut:].lstrip()
            if not parts:
                start = min(segment.start, document.duration_seconds)
                end = start
            parts.append(piece)
            length += len(piece) + bool(length)
            end = max(end, min(segment.end, document.duration_seconds))
            if text:
                finish()
    finish()
    if not chunks:
        raise TaskError('summary_empty', permanent=True)
    return chunks


class SummaryChapter(SummarySection):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)


class LectureSummaryDocument(SummarySection):
    schema_version: StrictInt = Field(default=1, ge=1, le=1)
    transcription_id: UUID
    transcription_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    profile: str = Field(pattern=r'^[a-f0-9]{64}$')
    language: str = Field(pattern=r'^(ru|en)$')
    duration_seconds: float = Field(ge=0, allow_inf_nan=False)
    chapters: list[SummaryChapter] = Field(min_length=1, max_length=128)

    @model_validator(mode='after')
    def timeline(self):
        previous = 0.0
        for chapter in self.chapters:
            if chapter.start < previous or chapter.end < chapter.start or chapter.end > self.duration_seconds:
                raise ValueError('Invalid summary chapter timeline')
            previous = chapter.start
        return self


class SummaryProgress(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: StrictInt = Field(default=1, ge=1, le=1)
    requests: StrictInt = Field(default=0, ge=0)
    nodes: dict[str, SummarySection] = Field(default_factory=dict)


class SummaryDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    id: UUID
    source_file_id: StrictInt = Field(gt=0)
    transcription_id: UUID
    transcription_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    profile: str = Field(pattern=r'^[a-f0-9]{64}$')
    relative_path: str
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    size_bytes: StrictInt = Field(gt=0)
    chapter_count: StrictInt = Field(gt=0)
    request_count: StrictInt = Field(ge=0)
    provider: str = Field(max_length=16)
    model: str = Field(min_length=1, max_length=255)
    document: LectureSummaryDocument = Field(exclude=True)


def summary_path(root, relative_path):
    root = Path(root).resolve()
    path = (root / relative_path).resolve()
    if path.parent != root / 'summaries' or path.suffix != '.json':
        raise ValueError('Invalid summary path')
    return path


def summary_available(artifact, root):
    try:
        return summary_path(root, artifact.relative_path).stat().st_size == artifact.size_bytes
    except (OSError, ValueError):
        return False


def summary_result(artifact):
    return {'artifact_id': str(artifact.id), 'file_id': artifact.source_file_id,
            'transcription_id': str(artifact.transcription_id), 'profile': artifact.profile,
            'chapter_count': artifact.chapter_count, 'request_count': artifact.request_count,
            'provider': artifact.provider, 'model': artifact.model,
            'result_url': f'/api/files/{artifact.source_file_id}/summary/result'}

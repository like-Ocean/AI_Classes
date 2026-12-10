import hashlib
import json
from pathlib import Path
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


def is_media(filename):
    return Path(filename).suffix.lower() in ('.mp4', '.webm', '.avi', '.mov', '.mp3', '.wav')


def transcription_profile(config):
    parameters = {'version': config.TRANSCRIPTION_VERSION, 'model': config.TRANSCRIPTION_MODEL,
                  'language': config.TRANSCRIPTION_LANGUAGE, 'device': 'cpu', 'compute_type': 'int8',
                  'beam_size': 5, 'vad_filter': True}
    return hashlib.sha256(json.dumps(parameters, sort_keys=True).encode()).hexdigest()


def transcription_key(file_id, source_hash, source_size, profile):
    return f'audio.transcribe:{profile}:{file_id}:{source_hash}:{source_size}'


class TranscriptionPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file_id: StrictInt = Field(gt=0)
    expected_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    expected_size: StrictInt = Field(ge=0)
    profile: str = Field(pattern=r'^[a-f0-9]{64}$')


class TranscriptSegment(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str = Field(max_length=100000)

    @model_validator(mode='after')
    def ordered(self):
        if self.end < self.start or '\x00' in self.text:
            raise ValueError('Invalid segment')
        return self


class TranscriptionDocument(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    schema_version: StrictInt = Field(default=1, ge=1, le=1)
    language: str = Field(pattern=r'^[a-z]{2,3}$')
    duration_seconds: float = Field(ge=0)
    segments: list[TranscriptSegment] = Field(max_length=100000)

    @model_validator(mode='after')
    def ordered(self):
        previous = 0.0
        for segment in self.segments:
            if segment.start < previous or segment.end > self.duration_seconds + 0.1:
                raise ValueError('Invalid segment timeline')
            previous = segment.start
        return self

    @property
    def text(self):
        return ' '.join(segment.text.strip() for segment in self.segments if segment.text.strip())


class TranscriptionDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    id: UUID
    source_file_id: StrictInt = Field(gt=0)
    source_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    source_size: StrictInt = Field(ge=0)
    profile: str = Field(pattern=r'^[a-f0-9]{64}$')
    relative_path: str
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    size_bytes: StrictInt = Field(gt=0)
    segment_count: StrictInt = Field(ge=0)
    duration_seconds: float = Field(ge=0, allow_inf_nan=False)
    language: str
    document: TranscriptionDocument = Field(exclude=True)


def transcript_path(root, relative_path):
    root = Path(root).resolve()
    path = (root / relative_path).resolve()
    if path.parent != root / 'transcriptions' or path.suffix != '.json':
        raise ValueError('Invalid transcription path')
    return path


def transcript_available(artifact, root):
    try:
        return transcript_path(root, artifact.relative_path).stat().st_size == artifact.size_bytes
    except (OSError, ValueError):
        return False


def transcription_result(artifact):
    return {'artifact_id': str(artifact.id), 'file_id': artifact.source_file_id,
            'result_url': f'/api/files/{artifact.source_file_id}/transcription/result',
            'summary_status_url': f'/api/files/{artifact.source_file_id}/summary',
            'srt_url': f'/api/files/{artifact.source_file_id}/transcription/subtitles.srt',
            'vtt_url': f'/api/files/{artifact.source_file_id}/transcription/subtitles.vtt',
            'segment_count': artifact.segment_count, 'duration_seconds': artifact.duration_seconds,
            'language': artifact.language, 'profile': artifact.profile}

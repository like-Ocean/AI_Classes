import hashlib
from dataclasses import dataclass
from pathlib import Path

from contracts.media_jobs import DocumentPayload

EXTENSIONS = {'.txt', '.md', '.pdf', '.doc', '.docx', '.jpg', '.jpeg', '.png'}
MAX_CHARS = 1_000_000


@dataclass(frozen=True)
class DocumentDraft:
    payload: DocumentPayload
    text: str

    def metadata(self):
        return {
            'file_id': self.payload.file_id, 'characters': len(self.text),
            'sha256': hashlib.sha256(self.text.encode()).hexdigest()
        }


def key(payload):
    return f'document.extract:v1:{payload.file_id}:{payload.expected_hash}:{payload.expected_size}'


def cache_path(root, payload):
    directory = Path(root).resolve() / 'documents'
    if directory.is_symlink():
        raise ValueError('Invalid cache directory')
    return directory / (hashlib.sha256(key(payload).encode()).hexdigest() + '.txt')


def cached_text(root, payload, metadata):
    path = cache_path(root, payload)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * MAX_CHARS:
        return None
    body = path.read_text(encoding='utf-8')
    if body and DocumentDraft(payload, body).metadata() == metadata:
        return body
    return None

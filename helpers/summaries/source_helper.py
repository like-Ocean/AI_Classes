import hashlib
from helpers.transcriptions.storage_helper import read_document
from helpers.transcriptions.transcription_helper import transcript_path


def read_source(artifact, config):
    path = transcript_path(config.PROCESSED_DIR, artifact.relative_path)
    document = read_document(path, config)
    if path.stat().st_size != artifact.size_bytes or hashlib.sha256(path.read_bytes()).hexdigest() != artifact.sha256:
        raise ValueError('Transcription checksum mismatch')
    return document



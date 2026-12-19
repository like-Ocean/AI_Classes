import hashlib

from .summary_helper import LectureSummaryDocument, summary_path


def read_summary(artifact, root, config):
    path = summary_path(root, artifact.relative_path)
    if path.is_symlink() or not 0 < path.stat().st_size <= config.SUMMARY_MAX_OUTPUT_BYTES:
        raise ValueError('Invalid summary size')
    data = path.read_bytes()
    if len(data) != artifact.size_bytes or hashlib.sha256(data).hexdigest() != artifact.sha256:
        raise ValueError('Invalid summary checksum')
    document = LectureSummaryDocument.model_validate_json(data)
    if (document.transcription_id, document.transcription_sha256, document.profile, len(document.chapters)) != (
        artifact.transcription_id, artifact.transcription_sha256, artifact.profile, artifact.chapter_count):
        raise ValueError('Invalid summary identity')
    return document

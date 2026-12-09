import hashlib
from helpers.jobs.job_helper import TaskError


def file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def copy_verified_source(source, destination, payload, cancelled):
    digest = hashlib.sha256()
    count = 0
    with source.open('rb') as incoming, destination.open('wb') as outgoing:
        while chunk := incoming.read(1024 * 1024):
            if cancelled.is_set():
                raise TaskError('worker_shutdown')
            count += len(chunk)
            if count > payload.expected_size:
                raise TaskError('file_integrity', permanent=True)
            digest.update(chunk)
            outgoing.write(chunk)
    if count != payload.expected_size or digest.hexdigest() != payload.expected_hash:
        raise TaskError('file_integrity', permanent=True)



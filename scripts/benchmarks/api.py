import argparse
import base64
import hashlib
import math
import mimetypes
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

import httpx

from .common import BenchmarkError, elapsed_seconds, save_report, utc_now


class API:
    def __init__(self, client, base_url):
        self.client = client
        self.base = base_url.rstrip('/')
        parts = urlsplit(self.base)
        if parts.scheme not in ('http', 'https') or not parts.netloc or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('', '/'):
            raise BenchmarkError('base_url_must_be_server_origin')

    def url(self, path):
        parts = urlsplit(path)
        if not path.startswith('/') or path.startswith('//') or parts.scheme or parts.netloc or parts.fragment or parts.query:
            raise BenchmarkError('unsafe_api_location')
        return self.base + path

    def request(self, method, path, *, expected=(200,), **kwargs):
        try:
            response = self.client.request(method, self.url(path), **kwargs)
        except (httpx.HTTPError, httpx.InvalidURL):
            raise BenchmarkError('api_connection_failed') from None
        if response.status_code not in expected:
            raise BenchmarkError(f'api_http_{response.status_code}')
        return response


def digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def upload(api, path, chunk_bytes, report, check_offset=False):
    size = path.stat().st_size
    started = time.perf_counter()
    digest = digest_file(path)
    report['hash_seconds'] = time.perf_counter() - started
    metadata = {'filename': path.name, 'sha256': digest,
                'filetype': mimetypes.guess_type(path.name)[0] or 'application/octet-stream'}
    metadata = ','.join(key + ' ' + base64.b64encode(value.encode()).decode() for key, value in metadata.items())
    tus = {'Tus-Resumable': '1.0.0'}
    started = time.perf_counter()
    created = api.request('POST', '/api/uploads', expected=(201,), headers={**tus,
        'Upload-Length': str(size), 'Upload-Metadata': metadata})
    location = created.headers.get('location', '')
    api.url(location)
    report['upload_session'] = location
    offset, transfer_seconds, checked = 0, 0.0, False
    with path.open('rb') as stream:
        while chunk := stream.read(chunk_bytes):
            tick = time.perf_counter()
            response = api.request('PATCH', location, expected=(204,), content=chunk, headers={**tus,
                'Content-Type': 'application/offset+octet-stream', 'Upload-Offset': str(offset)})
            transfer_seconds += time.perf_counter() - tick
            offset += len(chunk)
            if response.headers.get('upload-offset') != str(offset):
                raise BenchmarkError('unexpected_upload_offset')
            if check_offset and not checked and offset >= size / 2:
                head = api.request('HEAD', location, headers=tus)
                if head.headers.get('upload-offset') != str(offset):
                    raise BenchmarkError('head_offset_mismatch')
                checked = True
    report['transfer_seconds'] = transfer_seconds
    report['transfer_mib_per_second'] = size / 1024 ** 2 / transfer_seconds if transfer_seconds else None
    report['upload_seconds'] = time.perf_counter() - started
    tick = time.perf_counter()
    file = api.request('POST', location + '/complete').json()
    report['finalization_seconds'] = time.perf_counter() - tick
    report['file_id'], report['file_bytes'] = file['id'], size
    if file['file_size'] != size:
        raise BenchmarkError('registered_size_mismatch')
    actual = hashlib.sha256()
    tick = time.perf_counter()
    try:
        with api.client.stream('GET', api.url(f"/api/files/{file['id']}/download")) as response:
            if response.status_code != 200:
                raise BenchmarkError(f'api_http_{response.status_code}')
            for chunk in response.iter_bytes(1024 * 1024):
                actual.update(chunk)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise BenchmarkError('download_connection_failed') from None
    report['download_seconds'] = time.perf_counter() - tick
    report['contents_verified'] = actual.hexdigest() == digest
    if not report['contents_verified']:
        raise BenchmarkError('download_checksum_mismatch')
    return file['id']


def process(api, file_id, kind, timeout, poll_seconds, report):
    tick, deadline = time.perf_counter(), time.monotonic() + timeout
    job = api.request('POST', f'/api/files/{file_id}/{kind}', expected=(202,)).json()
    report['task_id'] = job['task_id']
    report['cached_before_request'] = job['status'] == 'done'
    while job['status'] not in ('done', 'failed'):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise BenchmarkError('job_wait_timeout')
        time.sleep(min(poll_seconds, remaining))
        job = api.request('GET', f"/api/jobs/{job['task_id']}").json()
    report['observed_job_wait_seconds'] = time.perf_counter() - tick
    report['attempts'] = job['attempts']
    for key in ('created_at', 'started_at', 'finished_at'):
        report['job_' + key] = job.get(key)
    report['job_status'] = job['status']
    if job['status'] == 'failed':
        report['job_error_code'] = job.get('error_code')
        raise BenchmarkError('media_processing_failed')
    if not report['cached_before_request']:
        report['last_attempt_seconds'] = elapsed_seconds(job['started_at'], job['finished_at'])
        report['queue_to_last_attempt_seconds'] = elapsed_seconds(job['created_at'], job['started_at'])
    status = api.request('GET', f'/api/files/{file_id}/{kind}').json()
    result = status.get('result')
    if status['status'] != 'done' or not result:
        raise BenchmarkError('processed_artifact_unavailable')
    if kind == 'transcription':
        report['audio_seconds'] = result['duration_seconds']
        duration = report.get('last_attempt_seconds')
        report['audio_minutes_per_processing_minute'] = result['duration_seconds'] / duration if duration else None
        report['transcription_profile'] = result['profile']
    else:
        report['page_count'] = result['page_count']
        report['converter_version'] = result['converter_version']
    again = api.request('POST', f'/api/files/{file_id}/{kind}', expected=(202,)).json()
    report['repeat_reused_task'] = again['task_id'] == job['task_id'] and again['status'] == 'done'
    if not report['repeat_reused_task']:
        raise BenchmarkError('repeat_did_not_reuse_task')


def main():
    parser = argparse.ArgumentParser(description='Measure one explicit test upload and optional media job; no .env access.')
    parser.add_argument('--base-url', required=True, help='Test API origin, without /api')
    parser.add_argument('--file', required=True, type=Path)
    parser.add_argument('--kind', choices=('upload', 'transcription', 'presentation'), default='upload')
    parser.add_argument('--chunk-mib', type=int, choices=range(1, 9), default=8)
    parser.add_argument('--timeout', type=float, default=2100)
    parser.add_argument('--poll-seconds', type=float, default=1)
    parser.add_argument('--check-offset', action='store_true')
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    token = os.environ.get('BENCHMARK_TOKEN', '')
    if not token:
        parser.error('Set BENCHMARK_TOKEN to a dedicated test teacher access token')
    if not math.isfinite(args.timeout) or not math.isfinite(args.poll_seconds) or args.timeout <= 0 or args.poll_seconds <= 0 or args.file.name.startswith('.env'):
        parser.error('Use positive durations and an explicit test material, never .env')
    if args.output.exists():
        parser.error('Output already exists; choose a new experiment filename')
    report = {'run_id': args.run_id, 'started_at': utc_now(), 'kind': args.kind, 'status': 'running'}
    code = 0
    try:
        with httpx.Client(headers={'Authorization': f'Bearer {token}'}, timeout=30, follow_redirects=False, trust_env=False) as client:
            api = API(client, args.base_url)
            file_id = upload(api, args.file, args.chunk_mib * 1024 ** 2, report, args.check_offset)
            if args.kind != 'upload':
                process(api, file_id, args.kind, args.timeout, args.poll_seconds, report)
        report['status'] = 'done'
    except (BenchmarkError, OSError, ValueError, KeyError, TypeError) as error:
        report['status'] = 'failed'
        report['error'] = str(error) if isinstance(error, BenchmarkError) else type(error).__name__
        code = 1
    report['finished_at'] = utc_now()
    save_report(args.output, report)
    print(f"{report['status']}: report saved; benchmark files remain registered for inspection")
    return code


if __name__ == '__main__':
    raise SystemExit(main())

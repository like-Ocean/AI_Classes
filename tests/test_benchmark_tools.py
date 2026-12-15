"""Standalone: python -m unittest tests.test_benchmark_tools (no app config or database)."""
import json
from pathlib import Path
import tempfile
import unittest

import httpx

from scripts.benchmarks.api import API, process, upload
from scripts.benchmarks.common import BenchmarkError, elapsed_seconds, save_report
from scripts.benchmarks.resources import container_states, memory_bytes, sample_containers, storage_snapshot
from unittest.mock import patch


class BenchmarkToolsTests(unittest.TestCase):
    def test_memory_units(self):
        self.assertEqual(memory_bytes('1.5GiB'), int(1.5 * 1024 ** 3))
        self.assertEqual(memory_bytes('32 MB'), 32000000)
        with self.assertRaises(BenchmarkError):
            memory_bytes('unknown')

    def test_container_stats_decodes_cpu_and_memory(self):
        rows = [{'Name': 'worker', 'MemUsage': '100MiB / 1GiB', 'CPUPerc': '125.4%', 'PIDs': '3'}]
        with patch('scripts.benchmarks.resources.docker_json', return_value=rows):
            result = sample_containers(['worker'])[0]
        self.assertEqual(result['memory_bytes'], 100 * 1024 ** 2)
        self.assertEqual(result['memory_limit_bytes'], 1024 ** 3)
        self.assertEqual(result['cpu_percent'], 125.4)

    def test_origin_and_location_reject_credentials_and_external_destinations(self):
        with httpx.Client() as client:
            api = API(client, 'https://test.example')
            self.assertEqual(api.url('/api/uploads/id'), 'https://test.example/api/uploads/id')
            for location in ('https://evil.example/path', '//evil.example/path', '/api/test?token=abc', ''):
                with self.subTest(location=location), self.assertRaises(BenchmarkError):
                    api.url(location)
            with self.assertRaises(BenchmarkError):
                API(client, 'https://secret@example.com')

    def test_error_does_not_include_private_response(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(403, text='secret transcript and token'))
        with httpx.Client(transport=transport) as client:
            with self.assertRaisesRegex(BenchmarkError, '^api_http_403$'):
                API(client, 'https://test.example').request('GET', '/api/jobs/123')

    def test_upload_records_offset_integrity_and_timings(self):
        payload, written = b'abcdefgh', bytearray()
        def handler(request):
            path = request.url.path
            if request.method == 'POST' and path == '/api/uploads':
                return httpx.Response(201, headers={'Location': '/api/uploads/id'})
            if request.method == 'PATCH':
                self.assertEqual(request.headers['upload-offset'], str(len(written)))
                written.extend(request.content)
                return httpx.Response(204, headers={'Upload-Offset': str(len(written))})
            if request.method == 'HEAD':
                return httpx.Response(200, headers={'Upload-Offset': str(len(written))})
            if path.endswith('/complete'):
                return httpx.Response(200, json={'id': 1, 'file_size': len(written)})
            return httpx.Response(200, content=payload)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lecture.txt'; path.write_bytes(payload)
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                report = {}
                self.assertEqual(upload(API(client, 'https://test.example'), path, 4, report, True), 1)
                self.assertTrue(report['contents_verified'])
                self.assertGreater(report['transfer_mib_per_second'], 0)
                self.assertEqual(written, payload)

    def test_download_integrity_failure(self):
        def handler(request):
            if request.url.path == '/api/uploads':
                return httpx.Response(201, headers={'Location': '/api/uploads/id'})
            if request.method == 'PATCH':
                return httpx.Response(204, headers={'Upload-Offset': '4'})
            if request.url.path.endswith('/complete'):
                return httpx.Response(200, json={'id': 1, 'file_size': 4})
            return httpx.Response(200, content=b'BAD!')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lecture.txt'; path.write_bytes(b'good')
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                with self.assertRaisesRegex(BenchmarkError, 'download_checksum_mismatch'):
                    upload(API(client, 'https://test.example'), path, 4, {})

    def test_cached_result_is_never_reported_as_processing_speed(self):
        job = {'task_id': 'id', 'status': 'done', 'attempts': 1}
        def handler(request):
            if request.method == 'POST':
                return httpx.Response(202, json=job)
            return httpx.Response(200, json={'status': 'done', 'result': {'duration_seconds': 60, 'profile': 'tiny'}})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            report = {}
            process(API(client, 'https://test.example'), 1, 'transcription', 10, 1, report)
            self.assertTrue(report['cached_before_request'])
            self.assertIsNone(report['audio_minutes_per_processing_minute'])
            self.assertNotIn('last_attempt_seconds', report)
            self.assertTrue(report['repeat_reused_task'])

    def test_fresh_job_timing_separates_queue_and_processing(self):
        calls = []
        def handler(request):
            if request.method == 'POST':
                calls.append(True)
                return httpx.Response(202, json={'task_id': 'id', 'status': 'pending' if len(calls) == 1 else 'done'})
            if request.url.path.startswith('/api/jobs/'):
                return httpx.Response(200, json={'task_id': 'id', 'status': 'done', 'attempts': 1,
                    'created_at': '2026-12-15T10:00:00Z', 'started_at': '2026-12-15T10:00:10Z',
                    'finished_at': '2026-12-15T10:00:40Z'})
            return httpx.Response(200, json={'status': 'done', 'result': {'duration_seconds': 60, 'profile': 'tiny'}})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client, patch('scripts.benchmarks.api.time.sleep'):
            report = {}
            process(API(client, 'https://test.example'), 1, 'transcription', 10, 1, report)
            self.assertEqual(report['queue_to_last_attempt_seconds'], 10)
            self.assertEqual(report['last_attempt_seconds'], 30)
            self.assertEqual(report['audio_minutes_per_processing_minute'], 2)

    def test_inspect_never_requests_container_environment(self):
        with patch('scripts.benchmarks.resources.docker_json', return_value=[]) as docker:
            container_states(['worker'])
            template = docker.call_args[0][0][2]
            self.assertNotIn('.Config.Env', template)
            self.assertIn('.State.OOMKilled', template)

    def test_storage_does_not_follow_symlinks_or_scan_env(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'source.txt').write_bytes(b'1234')
            (root / '.env').write_bytes(b'ignored')
            (root / 'alias').symlink_to(root / 'source.txt')
            result = storage_snapshot([root])[0]
            self.assertEqual(result['file_bytes'], 4)
            self.assertEqual(result['file_count'], 1)

    def test_report_is_private_and_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.json'
            save_report(path, {'ok': True})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                save_report(path, {})
            self.assertEqual(json.loads(path.read_text()), {'ok': True})
        self.assertEqual(elapsed_seconds('2026-12-15T10:00:00Z', '2026-12-15T10:01:00Z'), 60)


if __name__ == '__main__':
    unittest.main()

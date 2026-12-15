import argparse
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import time

from .common import BenchmarkError, save_report, utc_now

UNITS = {'B': 1, 'kB': 1000, 'KB': 1000, 'MB': 1000 ** 2, 'GB': 1000 ** 3,
         'KiB': 1024, 'MiB': 1024 ** 2, 'GiB': 1024 ** 3, 'TiB': 1024 ** 4}


def memory_bytes(value):
    match = re.fullmatch(r'\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]+)\s*', value)
    if match is None or match[2] not in UNITS:
        raise BenchmarkError('unrecognized_docker_memory_unit')
    return int(float(match[1]) * UNITS[match[2]])


def docker_json(arguments):
    try:
        result = subprocess.run(['docker', *arguments], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise BenchmarkError('docker_unavailable') from None
    if result.returncode:
        raise BenchmarkError('docker_command_failed')
    try:
        return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    except ValueError:
        raise BenchmarkError('invalid_docker_metrics') from None


def sample_containers(names):
    rows = docker_json(['stats', '--no-stream', '--format', '{{json .}}', *names])
    metrics = []
    for row in rows:
        used, limit = row['MemUsage'].split('/')
        metrics.append({'name': row['Name'], 'memory_bytes': memory_bytes(used),
            'memory_limit_bytes': memory_bytes(limit), 'cpu_percent': float(row['CPUPerc'].rstrip('%')),
            'pids': row['PIDs']})
    return metrics


def container_states(names):
    template = ('{"name":{{json .Name}},"container_id":{{json .Id}},"image_id":{{json .Image}},'
                '"started_at":{{json .State.StartedAt}},"status":{{json .State.Status}},'
                '"oom_killed":{{json .State.OOMKilled}},"exit_code":{{json .State.ExitCode}},'
                '"restart_count":{{json .RestartCount}},"memory_limit_bytes":{{json .HostConfig.Memory}},'
                '"nano_cpus":{{json .HostConfig.NanoCpus}},"pids_limit":{{json .HostConfig.PidsLimit}}}')
    rows = docker_json(['inspect', '--format', template, *names])
    for row in rows:
        row['name'] = row['name'].lstrip('/')
    return rows


def storage_snapshot(paths):
    result = []
    for name in paths:
        root = Path(name)
        if root.is_symlink() or not root.is_dir():
            raise BenchmarkError('storage_path_must_be_existing_host_directory')
        size, files = 0, 0
        for parent, directories, filenames in os.walk(root, followlinks=False):
            directories[:] = [item for item in directories if not item.startswith('.env')]
            for filename in filenames:
                if filename.startswith('.env'):
                    continue
                path = Path(parent) / filename
                try:
                    if not path.is_symlink() and path.is_file():
                        size += path.stat().st_size
                        files += 1
                except FileNotFoundError:
                    pass
        disk = shutil.disk_usage(root)
        result.append({'path': str(root), 'file_bytes': size, 'file_count': files,
                       'filesystem_free_bytes': disk.free, 'filesystem_total_bytes': disk.total})
    return result


def main():
    parser = argparse.ArgumentParser(description='Read Docker metrics and storage sizes on a test VPS; no .env access.')
    parser.add_argument('--container', action='append', required=True)
    parser.add_argument('--path', action='append', default=[])
    parser.add_argument('--seconds', type=float, default=1200)
    parser.add_argument('--interval', type=float, default=1)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not math.isfinite(args.interval) or args.seconds <= 0 or args.interval < 0.2 or any(name.startswith('-') for name in args.container):
        parser.error('Use positive durations, interval >= 0.2 and container names without leading hyphens')
    if args.output.exists():
        parser.error('Output already exists; choose a new experiment filename')
    stop = False
    def stopping(*_):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGTERM, stopping)
    signal.signal(signal.SIGINT, stopping)
    report = {'run_id': args.run_id, 'started_at': utc_now(), 'status': 'running',
              'host_system': platform.system(), 'host_machine': platform.machine(),
              'logical_cpu_count': os.cpu_count(), 'samples': [], 'sampled_peak_memory_bytes': {}}
    code = 0
    try:
        report['containers_before'] = container_states(args.container)
        report['storage_before'] = storage_snapshot(args.path)
        deadline = time.monotonic() + args.seconds
        while not stop and time.monotonic() < deadline:
            started = time.monotonic()
            rows = sample_containers(args.container)
            report['samples'].append({'at': utc_now(), 'containers': rows})
            for row in rows:
                peaks = report['sampled_peak_memory_bytes']
                peaks[row['name']] = max(peaks.get(row['name'], 0), row['memory_bytes'])
            time.sleep(max(0, min(args.interval - (time.monotonic() - started), deadline - time.monotonic())))
        report['containers_after'] = container_states(args.container)
        report['storage_after'] = storage_snapshot(args.path)
        before = {row['name']: row for row in report['containers_before']}
        report['container_restarted_or_oom'] = any(row['oom_killed'] or
            row['restart_count'] != before[row['name']]['restart_count'] or row['status'] != 'running'
            or row['container_id'] != before[row['name']]['container_id']
            or row['started_at'] != before[row['name']]['started_at']
            for row in report['containers_after'])
        report['status'] = 'done'
        report['stopped_by_user'] = stop
    except (BenchmarkError, OSError, ValueError, KeyError, TypeError) as error:
        report['status'] = 'failed'
        report['error'] = str(error) if isinstance(error, BenchmarkError) else type(error).__name__
        code = 1
    report['finished_at'] = utc_now()
    save_report(args.output, report)
    print(f"{report['status']}: resource report saved; sampled peaks are not guaranteed absolute peaks")
    return code


if __name__ == '__main__':
    raise SystemExit(main())

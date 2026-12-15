import json
import os
from datetime import datetime, timezone
from pathlib import Path


class BenchmarkError(Exception):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def save_report(path, report):
    descriptor = os.open(Path(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def elapsed_seconds(start, end):
    if not start or not end:
        return None
    duration = (datetime.fromisoformat(end.replace('Z', '+00:00')) -
                datetime.fromisoformat(start.replace('Z', '+00:00'))).total_seconds()
    return max(0, duration)

"""Opt in to cross-repository tests without adding the worker to the API runtime."""
import os
from pathlib import Path
import sys

import pytest


worker_root = os.getenv('MEDIA_WORKER_ROOT')
if worker_root:
    root = Path(worker_root).resolve()
    if not (root / 'worker' / 'runtime.py').is_file():
        raise RuntimeError('MEDIA_WORKER_ROOT must point to the media-worker repository')
    sys.path.append(str(root))

requires_worker = pytest.mark.skipif(not worker_root, reason='Set MEDIA_WORKER_ROOT for cross-service tests')

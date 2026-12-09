import asyncio
import json
from math import ceil
import os
from pathlib import Path
import sys

from helpers.jobs.job_helper import TaskError
from helpers.jobs.process_helper import start_process, stop_process


async def recognize(work, config):
    model_dir = Path(config.TRANSCRIPTION_MODEL_DIR).resolve()
    model_dir.mkdir(parents=True, exist_ok=True)
    (work / 'home').mkdir()
    (work / 'tmp').mkdir()
    parameters = {'model_name': config.TRANSCRIPTION_MODEL, 'language': config.TRANSCRIPTION_LANGUAGE,
                  'model_dir': str(model_dir), 'local_only': config.TRANSCRIPTION_LOCAL_FILES_ONLY,
                  'max_duration': config.TRANSCRIPTION_MAX_DURATION_SECONDS,
                  'max_segments': config.TRANSCRIPTION_MAX_SEGMENTS, 'max_chars': config.TRANSCRIPTION_MAX_TEXT_CHARS}
    script = Path(__file__).resolve().parents[2] / 'AI' / 'transcription_service.py'
    command = [sys.executable, str(script), '--input', str(work / 'source'),
               '--output', str(work / 'result.json'), '--parameters', json.dumps(parameters)]
    uid = config.TRANSCRIPTION_SANDBOX_UID
    if uid is not None:
        if sys.platform != 'linux' or os.geteuid() != 0:
            raise TaskError('transcription_failed', permanent=True)
        # Model cache is intentionally shared and writable by the recognizer UID.
        os.chown(model_dir, uid, uid)
        for directory, dirs, files in os.walk(work):
            os.chown(directory, uid, uid)
            for name in files:
                os.chown(Path(directory) / name, uid, uid)
        command = ['setpriv', f'--reuid={uid}', f'--regid={uid}', '--clear-groups', '--no-new-privs', *command]
    if sys.platform == 'linux':
        command = ['prlimit', f'--cpu={ceil(config.TRANSCRIPTION_TIMEOUT_SECONDS)}',
                   f'--fsize={max(config.TRANSCRIPTION_MAX_OUTPUT_BYTES, 1024 * 1024 * 1024)}', '--nofile=256', *command]
    environment = {'PATH': '/usr/local/bin:/usr/bin:/bin', 'HOME': str(work / 'home'),
        'TMPDIR': str(work / 'tmp'), 'LANG': 'C.UTF-8', 'OMP_NUM_THREADS': '1',
        'OPENBLAS_NUM_THREADS': '1', 'HF_HOME': str(model_dir / 'huggingface'), 'HF_HUB_DISABLE_TELEMETRY': '1'}
    try:
        process = await start_process(*command, cwd=work, env=environment,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
    except OSError:
        raise TaskError('transcription_failed') from None
    try:
        await asyncio.wait_for(process.wait(), config.TRANSCRIPTION_TIMEOUT_SECONDS)
        output = work / 'result.json'
        if process.returncode != 0 or output.is_symlink() or not output.is_file():
            raise TaskError('transcription_failed')
        if output.stat().st_size > config.TRANSCRIPTION_MAX_OUTPUT_BYTES:
            raise TaskError('transcription_limit', permanent=True)
        try:
            data = json.loads(output.read_bytes())
        except (ValueError, UnicodeError):
            raise TaskError('invalid_transcription', permanent=True) from None
        if isinstance(data, dict) and 'error_code' in data:
            code = data['error_code']
            raise TaskError(code, permanent=code in ('invalid_media', 'transcription_limit'))
        return output
    finally:
        await stop_process(process)

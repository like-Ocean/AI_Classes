import asyncio
import os
from math import ceil
from pathlib import Path
import shutil
import signal
import sys

from helpers.jobs.job_helper import TaskError


async def run_converter(work, config):
    executable = shutil.which(config.LIBREOFFICE_BIN)
    if executable is None:
        raise TaskError('converter_unavailable', permanent=True)
    profile = work / 'profile'
    profile.mkdir()
    (profile / 'user').mkdir()
    (profile / 'user' / 'registrymodifications.xcu').write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
        '<item oor:path="/org.openoffice.Office.Common/Load">'
        '<prop oor:name="UpdateMode" oor:op="fuse"><value>0</value></prop></item></oor:items>'
    )
    for name in ('out', 'home', 'tmp'):
        (work / name).mkdir()
    command = [executable, f'-env:UserInstallation={profile.as_uri()}', '--headless', '--nologo',
               '--nodefault', '--norestore', '--convert-to',
               'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"},'
               '"ExportNotesPages":{"type":"boolean","value":"false"}}',
               '--outdir', str(work / 'out'), str(work / 'source.pptx')]
    uid = config.PRESENTATION_SANDBOX_UID
    if uid is not None:
        if sys.platform != 'linux' or os.geteuid() != 0:
            raise TaskError('converter_unavailable', permanent=True)
        for directory, dirs, files in os.walk(work):
            os.chown(directory, uid, uid)
            for name in files:
                os.chown(Path(directory) / name, uid, uid)
        command = ['setpriv', f'--reuid={uid}', f'--regid={uid}', '--clear-groups', '--no-new-privs', *command]
    if sys.platform == 'linux':
        command = ['prlimit', f'--cpu={max(1, ceil(config.PRESENTATION_TIMEOUT_SECONDS))}',
                   f'--fsize={config.PRESENTATION_MAX_OUTPUT_BYTES}', '--nofile=256', *command]
    environment = {
        'PATH': '/usr/local/bin:/usr/bin:/bin', 'HOME': str(work / 'home'),
        'TMPDIR': str(work / 'tmp'), 'LANG': 'C.UTF-8', 'SAL_USE_VCLPLUGIN': 'svp',
    }
    try:
        process = await asyncio.create_subprocess_exec(*command, cwd=work, env=environment,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
    except OSError:
        raise TaskError('converter_unavailable', permanent=True) from None
    try:
        await asyncio.wait_for(process.wait(), config.PRESENTATION_TIMEOUT_SECONDS)
        if process.returncode != 0:
            raise TaskError('converter_failed')
        output = work / 'out' / 'source.pdf'
        if output.is_symlink() or not output.is_file():
            raise TaskError('converter_failed')
        return output
    finally:
        # Kill descendants even if the launcher exited before a helper process.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()

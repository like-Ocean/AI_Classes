import json
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from contracts.media_jobs import (
    DocumentPayload, FileInspectPayload, PresentationPayload, StorageCleanupPayload, SummaryPayload, TranscriptionPayload,
)
from tests.worker_support import requires_worker, worker_root


SOURCE = {'file_id': 42, 'expected_hash': 'a' * 64, 'expected_size': 512}


@pytest.mark.parametrize('job_type, schema, payload', [
    ('document.extract', DocumentPayload, SOURCE),
    ('file.inspect', FileInspectPayload, SOURCE),
    ('presentation.pdf', PresentationPayload, {**SOURCE, 'converter_version': 'libreoffice-pdf-v1'}),
    ('audio.transcribe', TranscriptionPayload, {**SOURCE, 'profile': 'b' * 64}),
    ('lecture.summary', SummaryPayload, {
        'file_id': 42, 'transcription_id': '79c7479a-94f9-4a73-90e7-cc967eab553b',
        'transcription_sha256': 'c' * 64, 'profile': 'd' * 64,
    }),
    ('storage.cleanup', StorageCleanupPayload, {}),
])
def test_existing_queue_rows_round_trip(job_type, schema, payload):
    assert schema.model_validate(payload).job_fields() == {'type': job_type, 'payload': payload}
    with pytest.raises(ValidationError):
        schema.model_validate({**payload, 'unexpected': True})


@requires_worker
def test_shared_media_contracts_match_worker():
    api = Path(__file__).resolve().parents[1] / 'contracts'
    worker = Path(worker_root).resolve() / 'contracts'
    for name in ('media_jobs.py', 'media_results.py', 'summary_schemas.py'):
        assert (api / name).read_text() == (worker / name).read_text(), name


@requires_worker
def test_worker_columns_match_api():
    # A separate interpreter ensures worker imports its own mappings, even though
    # both projects use top-level packages named models and core.
    from core.database import Base
    from sqlalchemy.dialects.postgresql import dialect

    result = subprocess.run(
        [sys.executable, '-c', """
import json
from models import Base
from sqlalchemy.dialects.postgresql import dialect

print(json.dumps({
    table.name: {column.name: [column.type.compile(dialect=dialect()), column.nullable]
                 for column in table.columns}
    for table in Base.metadata.tables.values()
}))
"""],
        cwd=worker_root, check=True, capture_output=True, text=True,
        env={'DB_NAME': 'contract', 'DB_USER': 'contract', 'DB_PASSWORD': 'unused'},
    )
    worker = json.loads(result.stdout)
    assert {'jobs', 'files', 'upload_sessions'} <= worker.keys()
    for name, columns in worker.items():
        api = Base.metadata.tables[name]
        for key, signature in columns.items():
            column = api.c[key]
            assert signature == [column.type.compile(dialect=dialect()), column.nullable], (name, key)

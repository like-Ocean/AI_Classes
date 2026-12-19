import asyncio
from pathlib import Path

import pytest

from core.config import settings
from models import Material
from tests.test_course_versions import open_draft
from tests.test_transcriptions import attachment_path
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.queue import PostgresQueue
    from worker.runtime import Worker


@pytest.fixture
async def attached_document(client, create_user, create_course_with_material, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, 'PROCESSED_DIR', str(tmp_path / 'processed'))
    monkeypatch.setattr(settings, 'PRESENTATION_WORK_DIR', str(tmp_path / 'work'))
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher, text_content='Введение')
    upload = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                               files={'file': ('source.txt', 'Первая строка\x00\nТекст'.encode(), 'text/plain')})
    assert upload.status_code == 201
    file_id = upload.json()['id']
    response = await client.post(attachment_path(course), headers=teacher.headers, json=[file_id])
    assert response.status_code == 200, response.text
    return teacher, course, file_id, upload.json()['document_status_url']


async def content(factory, course):
    async with factory() as db:
        return (await db.get(Material, course.material_id)).text_content


@requires_worker
async def test_extract_cache_and_integrity(attached_document, client, session_factory, create_course_with_material):
    owner, course, file_id, url = attached_document
    assert await content(session_factory, course) == 'Введение'
    requests = await asyncio.gather(*(client.post(url, headers=owner.headers) for _ in range(3)))
    assert len({item.json()['task_id'] for item in requests}) == 1
    assert all(item.status_code == 202 and item.json()['status'] == 'pending' for item in requests)
    queue = PostgresQueue(session_factory, 'doc')
    await Worker(queue).execute(await queue.claim(('document.extract',)))
    status = (await client.get(url, headers=owner.headers)).json()
    assert status['status'] == 'done', status
    assert 'text' not in status['result']
    expected = 'Первая строка\nТекст'
    result = await client.get(url + '/result', headers=owner.headers)
    assert result.text == expected and 'no-store' in result.headers['cache-control']
    assert await content(session_factory, course) == 'Введение\n\n--- Следующий файл ---\n\n' + expected
    other = await create_course_with_material(owner, title='Second', text_content=None)
    for _ in range(2):
        response = await client.post(attachment_path(other), headers=owner.headers, json=[file_id])
        assert response.status_code == 200, response.text
    assert await content(session_factory, other) == expected
    assert await queue.claim(('document.extract',)) is None
    next((Path(settings.PROCESSED_DIR) / 'documents').glob('*.txt')).write_text('tamper')
    assert (await client.get(url + '/result', headers=owner.headers)).status_code == 409
    assert (await client.post(url, headers=owner.headers)).json()['status'] == 'pending'
    await Worker(queue).execute(await queue.claim(('document.extract',)))
    assert await content(session_factory, other) == expected


@requires_worker
async def test_publication_during_extraction(attached_document, client, session_factory):
    owner, course, _, url = attached_document
    queue = PostgresQueue(session_factory, 'doc')
    claim = await queue.claim(('document.extract',))
    await open_draft(client, owner, course.course_id)
    await Worker(queue).execute(claim)
    assert (await client.get(url, headers=owner.headers)).json()['status'] == 'done'
    assert await content(session_factory, course) == 'Введение'


@requires_worker
async def test_document_access_and_failure(attached_document, create_user, client, session_factory, monkeypatch):
    owner, course, _, url = attached_document
    stranger = await create_user('teacher')
    for method, suffix in [('GET', ''), ('GET', '/result'), ('POST', '')]:
        assert (await client.request(method, url + suffix, headers=stranger.headers)).status_code == 403
    queue = PostgresQueue(session_factory, 'doc')
    claim = await queue.claim(('document.extract',))
    from helpers.jobs.job_helper import TaskError

    async def fail(*args):
        raise TaskError('invalid_document', permanent=True)

    monkeypatch.setattr('worker.handlers.document_extract.parse', fail)
    await Worker(queue).execute(claim)
    assert (await client.get(url, headers=owner.headers)).json()['error_code'] == 'invalid_document'
    assert await content(session_factory, course) == 'Введение'
    retry = await client.post(f'/api/jobs/{claim.id}/retry', headers=owner.headers)
    assert retry.json()['status'] == 'pending'


@requires_worker
async def test_draft_attachment_enqueues_without_rewriting_snapshot(client, create_user, create_course_with_material,
                                                                    session_factory, tmp_path, monkeypatch):
    from tests.test_course_versions import save

    monkeypatch.setattr(settings, 'PROCESSED_DIR', str(tmp_path / 'processed'))
    monkeypatch.setattr(settings, 'PRESENTATION_WORK_DIR', str(tmp_path / 'work'))
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher)
    draft = await open_draft(client, teacher, course.course_id)
    upload = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                               files={'file': ('notes.md', b'Useful notes', 'text/markdown')})
    draft['content']['modules'][0]['materials'][0]['file_ids'] = [upload.json()['id']]
    saved = await save(client, teacher, course.course_id, draft)
    assert saved.status_code == 200, saved.text
    queue = PostgresQueue(session_factory, 'draft')
    await Worker(queue).execute(await queue.claim(('document.extract',)))
    url = upload.json()['document_status_url']
    assert (await client.get(url + '/result', headers=teacher.headers)).text == 'Useful notes'
    assert (await open_draft(client, teacher, course.course_id)) == saved.json()

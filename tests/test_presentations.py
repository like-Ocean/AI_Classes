import asyncio
import io
from pathlib import Path
from uuid import UUID
import zipfile

import pytest
from pptx import Presentation
from PyPDF2 import PdfWriter
from sqlalchemy import func, select, update

from core.config import settings
from helpers.jobs.job_helper import TaskError
from helpers.presentations.presentation_helper import artifact_path
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.helpers.presentations.validation_helper import validate_pptx
    from worker.handlers.presentation_pdf import convert_presentation
    from worker.queue import PostgresQueue
    from worker.runtime import Worker
from models import Job, PresentationArtifact


def slides_bytes(count=2):
    presentation = Presentation()
    for number in range(count):
        slide = presentation.slides.add_slide(presentation.slide_layouts[5])
        slide.shapes.title.text = f'Slide {number + 1}'
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


@pytest.fixture
async def presentation(client, create_user, create_course_with_material):
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher)
    uploaded = await client.post('/api/teacher/files/upload', headers=teacher.headers,
        files={'file': ('slides.pptx', slides_bytes(), 'application/vnd.openxmlformats-officedocument.presentationml.presentation')})
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()['id']
    assert uploaded.json()['presentation_status_url'] == f'/api/files/{file_id}/presentation'
    path = f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}/materials/{course.material_id}/files'
    attached = await client.post(path, headers=teacher.headers, json=[file_id])
    assert attached.status_code == 200, attached.text
    status = await client.get(f'/api/files/{file_id}/presentation', headers=teacher.headers)
    assert status.json()['status'] == 'pending'
    return teacher, course, file_id, UUID(status.json()['task_id'])


@pytest.fixture
def fake_converter(monkeypatch):
    calls = []

    async def render(work, config):
        calls.append(work)
        output = work / 'render.pdf'
        writer = PdfWriter()
        for _ in range(2):
            writer.add_blank_page(width=720, height=540)
        with output.open('wb') as stream:
            writer.write(stream)
        return output

    monkeypatch.setattr('worker.handlers.presentation_pdf.run_converter', render)
    return calls


@requires_worker
async def test_cached_conversion_permissions_range_and_detachment(
    presentation, client, session_factory, fake_converter, create_user, enroll_student
):
    teacher, course, file_id, task_id = presentation
    student = await create_user('student')
    stranger = await create_user('teacher')
    await enroll_student(student, teacher, course.course_id)
    url = f'/api/files/{file_id}/presentation'
    assert (await client.post(url, headers=student.headers)).status_code == 403
    for suffix in ('', '/pdf'):
        assert (await client.get(url + suffix, headers=stranger.headers)).status_code == 403
        assert (await client.get(url + suffix)).status_code == 401
    responses = await asyncio.gather(*[client.post(url, headers=teacher.headers) for _ in range(4)])
    assert all(reply.json()['task_id'] == str(task_id) for reply in responses)
    queue = PostgresQueue(session_factory, 'presentation-test')
    claimed = await queue.claim(('presentation.pdf',))
    await Worker(queue).execute(claimed)
    result = (await client.get(url, headers=student.headers)).json()
    assert result['status'] == 'done', result
    assert result['result']['page_count'] == 2
    assert len(fake_converter) == 1
    pdf = await client.get(url + '/pdf', headers={**student.headers, 'Range': 'bytes=0-4'})
    assert pdf.status_code == 206 and pdf.content == b'%PDF-'
    assert pdf.headers['cache-control'] == 'private, no-store'
    assert pdf.headers['content-disposition'].startswith('inline;')
    assert (await client.get(url + '/pdf', headers={**student.headers, 'Range': 'bytes=99999999-'})).status_code == 416
    repeated = await client.post(url, headers=teacher.headers)
    assert repeated.json()['status'] == 'done'
    assert await queue.claim(('presentation.pdf',)) is None
    detach = f'/api/teacher/courses/{course.course_id}/modules/{course.module_id}/materials/{course.material_id}/files/{file_id}'
    assert (await client.delete(detach, headers=teacher.headers)).status_code == 200
    assert (await client.get(url + '/pdf', headers=student.headers)).status_code == 403


@requires_worker
async def test_cache_survives_render_before_commit_and_rejects_stale_publication(
    presentation, client, session_factory, fake_converter
):
    teacher, _, file_id, task_id = presentation
    old = PostgresQueue(session_factory, 'old')
    claimed = await old.claim(('presentation.pdf',))
    draft = await convert_presentation(claimed.payload, session_factory, settings)
    async with session_factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(lease_expires_at=func.clock_timestamp()))
        await db.commit()
    assert not await old.finish(claimed, draft)
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(PresentationArtifact)) == 0
    new = PostgresQueue(session_factory, 'restarted')
    assert await new.claim(('presentation.pdf',)) is None  # recovery schedules retry with backoff
    async with session_factory() as db:
        await db.execute(update(Job).where(Job.id == task_id).values(available_at=func.clock_timestamp()))
        await db.commit()
    retry = await new.claim(('presentation.pdf',))
    await Worker(new).execute(retry)
    assert len(fake_converter) == 1  # persistent manifest reused after the interruption
    status = (await client.get(f'/api/files/{file_id}/presentation', headers=teacher.headers)).json()
    assert status['status'] == 'done'
    async with session_factory() as db:
        artifact = await db.scalar(select(PresentationArtifact))
        assert artifact.id == draft.id


@requires_worker
async def test_missing_cache_can_be_rebuilt(presentation, client, session_factory, fake_converter):
    teacher, _, file_id, _ = presentation
    queue = PostgresQueue(session_factory, 'cache-test')
    await Worker(queue).execute(await queue.claim(('presentation.pdf',)))
    async with session_factory() as db:
        artifact = await db.scalar(select(PresentationArtifact))
        artifact_path(settings.PROCESSED_DIR, artifact.relative_path).unlink()
    url = f'/api/files/{file_id}/presentation'
    assert (await client.get(url, headers=teacher.headers)).json()['error_code'] == 'cache_missing'
    assert (await client.post(url, headers=teacher.headers)).json()['status'] == 'pending'
    await Worker(queue).execute(await queue.claim(('presentation.pdf',)))
    assert len(fake_converter) == 2
    assert (await client.get(url + '/pdf', headers=teacher.headers)).status_code == 200


@pytest.mark.parametrize('code', ['converter_unavailable', 'invalid_pdf', 'unsupported_presentation'])
@requires_worker
async def test_conversion_failure_keeps_source_available(
    code, presentation, client, session_factory, monkeypatch
):
    teacher, _, file_id, task_id = presentation

    async def fail(*args):
        raise TaskError(code, permanent=True)

    monkeypatch.setattr('worker.handlers.presentation_pdf.run_converter', fail)
    queue = PostgresQueue(session_factory, 'failure-test')
    await Worker(queue).execute(await queue.claim(('presentation.pdf',)))
    url = f'/api/files/{file_id}/presentation'
    status = (await client.get(url, headers=teacher.headers)).json()
    assert status['status'] == 'failed' and status['error_code'] == code
    assert (await client.get(f'/api/files/{file_id}/download', headers=teacher.headers)).status_code == 200
    assert (await client.get(url + '/pdf', headers=teacher.headers)).status_code == 404
    assert not list(Path(settings.PRESENTATION_WORK_DIR).glob('presentation-*'))
    assert (await client.post(f'/api/jobs/{task_id}/retry', headers=teacher.headers)).status_code == 202


@pytest.mark.parametrize('mode', ['invalid', 'external', 'macro', 'too_many', 'traversal'])
@requires_worker
async def test_invalid_or_active_presentations_are_rejected(mode, tmp_path):
    path = tmp_path / 'test.pptx'
    data = slides_bytes()
    if mode == 'invalid':
        path.write_bytes(b'not a presentation')
    else:
        path.write_bytes(data)
        if mode != 'too_many':
            with zipfile.ZipFile(path, 'a') as archive:
                if mode == 'external':
                    archive.writestr('ppt/external.rels', '<Relationships><Relationship TargetMode="External" Target="https://example.com/test"/></Relationships>')
                elif mode == 'macro':
                    archive.writestr('ppt/vbaProject.bin', b'content')
                else:
                    archive.writestr('../bad.xml', '<test/>')
    with pytest.raises(TaskError):
        validate_pptx(path, 1 if mode == 'too_many' else 500)


@requires_worker
async def test_converter_timeout_kills_process_and_cleans_workdir(tmp_path):
    from worker.helpers.presentations.converter_helper import run_converter
    work = tmp_path / 'work'
    work.mkdir()
    binary = tmp_path / 'converter'
    binary.write_text('#!/bin/sh\necho $$ > launcher.pid\nsleep 30 &\necho $! > child.pid\nwait\n')
    binary.chmod(0o755)
    config = settings.model_copy(update={'LIBREOFFICE_BIN': str(binary), 'PRESENTATION_TIMEOUT_SECONDS': 3})
    with pytest.raises(TimeoutError):
        await run_converter(work, config)
    # The launcher and its child belonged to the killed process group.
    import os
    for name in ('launcher.pid', 'child.pid'):
        pid = int((work / name).read_text())
        for _ in range(30):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail(f'Converter child {pid} was not reaped')


@requires_worker
async def test_pdf_cors_exposes_range_headers(presentation, client, session_factory, fake_converter):
    teacher, _, file_id, _ = presentation
    queue = PostgresQueue(session_factory, 'cors-test')
    await Worker(queue).execute(await queue.claim(('presentation.pdf',)))
    response = await client.get(f'/api/files/{file_id}/presentation/pdf',
        headers={**teacher.headers, 'Origin': settings.CORS_ORIGINS[0], 'Range': 'bytes=0-4'})
    assert response.status_code == 206
    exposed = response.headers['access-control-expose-headers'].lower()
    assert 'accept-ranges' in exposed and 'content-range' in exposed


@requires_worker
async def test_invalid_converter_output_is_not_published(presentation, client, session_factory, monkeypatch):
    teacher, _, file_id, _ = presentation

    async def invalid_output(work, config):
        output = work / 'invalid.pdf'
        output.write_bytes(b'not a PDF')
        return output

    monkeypatch.setattr('worker.handlers.presentation_pdf.run_converter', invalid_output)
    queue = PostgresQueue(session_factory, 'invalid-pdf-test')
    await Worker(queue).execute(await queue.claim(('presentation.pdf',)))
    status = (await client.get(f'/api/files/{file_id}/presentation', headers=teacher.headers)).json()
    assert status['status'] == 'failed' and status['error_code'] == 'invalid_pdf'
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(PresentationArtifact)) == 0


@requires_worker
async def test_cancelled_conversion_cleans_work_and_remains_retryable(
    presentation, client, session_factory, monkeypatch
):
    teacher, _, file_id, _ = presentation
    entered = asyncio.Event()

    async def blocked(work, config):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr('worker.handlers.presentation_pdf.run_converter', blocked)
    queue = PostgresQueue(session_factory, 'cancel-test')
    executing = asyncio.create_task(Worker(queue).execute(await queue.claim(('presentation.pdf',))))
    await asyncio.wait_for(entered.wait(), 5)
    executing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await executing
    status = (await client.get(f'/api/files/{file_id}/presentation', headers=teacher.headers)).json()
    assert status['status'] == 'pending' and status['error_code'] == 'worker_shutdown'
    assert not list(Path(settings.PRESENTATION_WORK_DIR).glob('presentation-*'))
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(PresentationArtifact)) == 0


@requires_worker
async def test_ordinary_hyperlinks_do_not_block_conversion(tmp_path):
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = 'Course link'
    slide.shapes.title.text_frame.paragraphs[0].runs[0].hyperlink.address = 'https://example.com/course'
    path = tmp_path / 'links.pptx'
    presentation.save(path)
    assert validate_pptx(path, 500) == 1

import asyncio
import base64
import errno
import hashlib
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from core.config import settings
from helpers.uploads import storage_helper as storage
from models import File, Job, UploadSession
from service import upload_service

TUS = {'Tus-Resumable': '1.0.0'}


def metadata(data, filename='lecture.txt', **overrides):
    values = {'filename': filename, 'filetype': 'text/plain', 'sha256': hashlib.sha256(data).hexdigest(), **overrides}
    return ','.join(f'{key} {base64.b64encode(value.encode()).decode()}' for key, value in values.items())


async def start(client, owner, data=b'abcdefgh', **kwargs):
    response = await client.post('/api/uploads', headers={**owner.headers, **TUS,
        'Upload-Length': str(len(data)), 'Upload-Metadata': metadata(data, **kwargs)})
    assert response.status_code == 201, response.text
    return response.headers['location']


async def patch(client, owner, url, data, offset=0, **headers):
    return await client.patch(url, content=data, headers={**owner.headers, **TUS,
        'Content-Type': 'application/offset+octet-stream', 'Upload-Offset': str(offset), **headers})


async def offset(client, owner, url):
    response = await client.head(url, headers={**owner.headers, **TUS})
    assert response.status_code == 200, response.headers
    return int(response.headers['upload-offset'])


async def test_resume_at_halfway_and_register_only_after_verification(client, create_user, session_factory):
    owner = await create_user('teacher')
    content = b'0123456789' * 10000
    url = await start(client, owner, content)
    assert await offset(client, owner, url) == 0
    assert (await patch(client, owner, url, content[:50000])).status_code == 204
    status = (await client.get(url + '/status', headers=owner.headers)).json()
    assert status['status'] == 'uploading' and status['uploaded_bytes'] == 50000
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 409
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 0
    # A new API request/session resumes from the DB offset, without resending the prefix.
    assert await offset(client, owner, url) == 50000
    replay = await patch(client, owner, url, content[:50000])
    assert replay.status_code == 409 and replay.headers['upload-offset'] == '50000'
    assert (await patch(client, owner, url, content[50000:], 50000)).status_code == 204
    status = (await client.get(url + '/status', headers=owner.headers)).json()
    assert status['status'] == 'uploaded' and status['file'] is None
    result = await client.post(url + '/complete', headers=owner.headers)
    assert result.status_code == 200, result.text
    file_id = result.json()['id']
    assert (await client.get(f'/api/files/{file_id}/download', headers=owner.headers)).content == content
    assert (await client.post(url + '/complete', headers=owner.headers)).json()['id'] == file_id
    head = await client.head(url, headers={**owner.headers, **TUS})
    assert head.headers['upload-offset'] == str(len(content)) and 'upload-expires' not in head.headers
    status = (await client.get(url + '/status', headers=owner.headers)).json()
    assert status['status'] == 'completed' and status['file']['id'] == file_id
    async with session_factory() as db:
        file = await db.get(File, file_id)
        assert file.file_hash == hashlib.sha256(content).hexdigest()
        assert await db.scalar(select(func.count()).select_from(File)) == 1
        assert await db.scalar(select(func.count()).select_from(Job)) == 0
    directory = storage.session_directory(UUID(url.rsplit('/', 1)[1]), settings)
    assert not (directory / 'data.part').exists()


async def test_tus_discovery_versions_and_method_override(client, create_user):
    capabilities = await client.options('/api/uploads')
    assert capabilities.status_code == 204
    assert capabilities.headers['tus-version'] == '1.0.0'
    assert 'checksum' in capabilities.headers['tus-extension']
    owner = await create_user('teacher')
    bad = await client.post('/api/uploads', headers={**owner.headers, 'Tus-Resumable': '2.0.0'})
    assert bad.status_code == 412 and bad.headers['tus-version'] == '1.0.0'
    assert (await client.post('/api/uploads', headers=owner.headers)).status_code == 412
    url = await start(client, owner, b'ab')
    response = await client.post(url, content=b'ab', headers={**owner.headers, **TUS,
        'X-HTTP-Method-Override': 'PATCH', 'Upload-Offset': '0', 'Content-Type': 'application/offset+octet-stream'})
    assert response.status_code == 204 and response.headers['upload-offset'] == '2'
    assert response.headers['tus-resumable'] == '1.0.0'
    assert response.headers['cache-control'] == 'private, no-store'


async def test_upload_permissions_and_admin_keep_original_owner(client, create_user, session_factory):
    owner, stranger, student, admin = [await create_user(role) for role in ('teacher', 'teacher', 'student', 'admin')]
    assert (await client.post('/api/uploads', headers=TUS)).status_code == 401
    assert (await client.post('/api/uploads', headers={**student.headers, **TUS})).status_code == 403
    url = await start(client, owner)
    for action in ('head', 'patch', 'delete'):
        response = await getattr(client, action)(url, headers={**stranger.headers, **TUS, 'Upload-Offset': '0',
                                                           'Content-Type': 'application/offset+octet-stream'})
        assert response.status_code == 403, response.text
        assert 'upload-offset' not in response.headers
    for suffix in ('/status', '/complete'):
        method = client.get if suffix == '/status' else client.post
        assert (await method(url + suffix, headers=stranger.headers)).status_code == 403
    assert (await client.head('/api/uploads/' + str(uuid4()), headers={**owner.headers, **TUS})).status_code == 404
    assert (await patch(client, owner, url, b'abcdefgh')).status_code == 204
    completed = await client.post(url + '/complete', headers=admin.headers)
    assert completed.status_code == 200, completed.text
    async with session_factory() as db:
        assert (await db.get(File, completed.json()['id'])).uploaded_by == owner.id


@pytest.mark.parametrize('algorithm', ['sha1', 'sha256'])
async def test_per_chunk_checksum_and_whole_file_integrity(algorithm, client, create_user):
    owner = await create_user('teacher')
    data = b'verified bytes'
    url = await start(client, owner, data)
    wrong = base64.b64encode(hashlib.new(algorithm, b'wrong').digest()).decode()
    failed = await patch(client, owner, url, data, **{'Upload-Checksum': f'{algorithm} {wrong}'})
    assert failed.status_code == 460 and failed.headers['tus-resumable'] == '1.0.0'
    assert await offset(client, owner, url) == 0
    valid = base64.b64encode(hashlib.new(algorithm, data).digest()).decode()
    assert (await patch(client, owner, url, data, **{'Upload-Checksum': f'{algorithm} {valid}'})).status_code == 204
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 200


async def test_wrong_complete_sha_never_registers_file(client, create_user, session_factory):
    owner = await create_user('teacher')
    url = await start(client, owner, b'good')
    assert (await patch(client, owner, url, b'evil')).status_code == 204
    result = await client.post(url + '/complete', headers=owner.headers)
    assert result.status_code == 422
    assert (await client.get(url + '/status', headers=owner.headers)).json()['error_code'] == 'checksum_mismatch'
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 0
    assert (await client.delete(url, headers={**owner.headers, **TUS})).status_code == 204


@pytest.mark.parametrize('case', ['filename', 'path', 'extension', 'sha256', 'base64', 'duplicate', 'length', 'size', 'deferred'])
async def test_invalid_creation_is_rejected(case, client, create_user, session_factory):
    owner = await create_user('teacher')
    headers = {**owner.headers, **TUS, 'Upload-Length': '4', 'Upload-Metadata': metadata(b'data')}
    expected = 400
    if case == 'filename': headers['Upload-Metadata'] = metadata(b'data', filename='bad\r\nname.txt')
    elif case == 'path': headers['Upload-Metadata'] = metadata(b'data', filename='../name.txt')
    elif case == 'extension': headers['Upload-Metadata'] = metadata(b'data', filename='name.exe')
    elif case == 'sha256': headers['Upload-Metadata'] = metadata(b'data', sha256='not-a-digest')
    elif case == 'base64': headers['Upload-Metadata'] = 'filename !!!'
    elif case == 'duplicate': headers['Upload-Metadata'] += ',filename YS50eHQ='
    elif case == 'length': headers['Upload-Length'] = '-1'
    elif case == 'size': headers['Upload-Length'] = str(settings.MAX_FILE_SIZE + 1); expected = 413
    else: headers['Upload-Defer-Length'] = '1'
    response = await client.post('/api/uploads', headers=headers)
    assert response.status_code == expected, response.text
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(UploadSession)) == 0


async def test_chunk_size_content_type_and_numeric_offset(client, create_user, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner, b'abcdef')
    monkeypatch.setattr(settings, 'UPLOAD_MAX_CHUNK_SIZE', 2)
    assert (await patch(client, owner, url, b'abc')).status_code == 413
    assert await offset(client, owner, url) == 0
    assert (await patch(client, owner, url, b'ab', **{'Content-Type': 'application/octet-stream'})).status_code == 415
    assert (await patch(client, owner, url, b'ab', **{'Upload-Offset': 'one'})).status_code == 400
    for position in (0, 2, 4):
        assert (await patch(client, owner, url, b'abcdef'[position:position + 2], position)).status_code == 204
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 200


async def test_concurrent_patch_and_complete_do_not_duplicate(client, create_user, session_factory):
    owner = await create_user('teacher')
    url = await start(client, owner, b'abcdefgh')
    responses = await asyncio.gather(*[patch(client, owner, url, b'abcd') for _ in range(2)])
    assert sorted(response.status_code for response in responses) == [204, 409]
    assert await offset(client, owner, url) == 4
    assert (await patch(client, owner, url, b'efgh', 4)).status_code == 204
    replies = await asyncio.gather(*[client.post(url + '/complete', headers=owner.headers) for _ in range(2)])
    assert all(reply.status_code == 200 for reply in replies)
    assert len({reply.json()['id'] for reply in replies}) == 1
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 1


async def test_deduplication_matches_existing_multipart_and_other_sessions(client, create_user, session_factory):
    owner = await create_user('teacher')
    original = await client.post('/api/teacher/files/upload', files={'file': ('old.txt', b'abcdefgh', 'text/plain')}, headers=owner.headers)
    assert original.status_code == 201
    urls = [await start(client, owner) for _ in range(2)]
    for url in urls: assert (await patch(client, owner, url, b'abcdefgh')).status_code == 204
    replies = await asyncio.gather(*[client.post(url + '/complete', headers=owner.headers) for url in urls])
    assert all(reply.status_code == 200 and reply.json()['id'] == original.json()['id'] for reply in replies)
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 1


async def test_unconfirmed_disk_tail_is_trimmed_before_resume(client, create_user, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner)
    assert (await patch(client, owner, url, b'abcd')).status_code == 204
    original = storage.append_chunk

    def fail_after_write(*args):
        original(*args)
        raise OSError(errno.EIO, 'simulated loss before offset commit')

    monkeypatch.setattr(storage, 'append_chunk', fail_after_write)
    assert (await patch(client, owner, url, b'efgh', 4)).status_code == 503
    monkeypatch.setattr(storage, 'append_chunk', original)
    assert await offset(client, owner, url) == 4
    part = storage.session_directory(UUID(url.rsplit('/', 1)[1]), settings) / 'data.part'
    assert part.read_bytes() == b'abcd'
    assert (await patch(client, owner, url, b'efgh', 4)).status_code == 204
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 200


async def test_lost_offset_commit_ack_preserves_confirmed_bytes(client, create_user, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner)
    original, failed = AsyncSession.commit, []

    async def lose_ack(db):
        changing = any(isinstance(record, UploadSession) and record.status == 'uploaded' for record in db.dirty)
        await original(db)
        if changing and not failed:
            failed.append(True)
            raise SQLAlchemyError('simulated lost commit acknowledgement')

    monkeypatch.setattr(AsyncSession, 'commit', lose_ack)
    assert (await patch(client, owner, url, b'abcdefgh')).status_code == 503
    monkeypatch.setattr(AsyncSession, 'commit', original)
    assert await offset(client, owner, url) == 8
    assert (await patch(client, owner, url, b'abcdefgh')).status_code == 409
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 200


@pytest.mark.parametrize('committed', [False, True])
async def test_completion_recovers_from_uncertain_registration(committed, client, create_user, session_factory, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner)
    assert (await patch(client, owner, url, b'abcdefgh')).status_code == 204
    original, failed = AsyncSession.commit, []

    async def fail_registration(db):
        changing = any(isinstance(record, UploadSession) and record.status == 'completed' for record in db.dirty)
        if changing and not failed:
            failed.append(True)
            if committed: await original(db)
            raise SQLAlchemyError('simulated registration interruption')
        await original(db)

    monkeypatch.setattr(AsyncSession, 'commit', fail_registration)
    first = await client.post(url + '/complete', headers=owner.headers)
    assert first.status_code == 503, first.text
    monkeypatch.setattr(AsyncSession, 'commit', original)
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == int(committed)
    completed = await client.post(url + '/complete', headers=owner.headers)
    assert completed.status_code == 200, completed.text
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 1
    assert not (storage.session_directory(UUID(url.rsplit('/', 1)[1]), settings) / 'data.part').exists()


async def test_stream_disconnect_keeps_previous_offset(client, create_user, db_session):
    owner = await create_user('teacher')
    url = await start(client, owner)
    events = iter([{'type': 'http.request', 'body': b'ab', 'more_body': True}, {'type': 'http.disconnect'}])

    async def receive(): return next(events)

    request = Request({'type': 'http', 'method': 'PATCH', 'headers': [
        (b'upload-offset', b'0'), (b'content-type', b'application/offset+octet-stream'), (b'content-length', b'8')]}, receive)
    with pytest.raises(HTTPException) as error:
        await upload_service.append_upload(UUID(url.rsplit('/', 1)[1]), request, owner, db_session)
    assert error.value.status_code == 400
    assert await offset(client, owner, url) == 0
    assert not list(storage.session_directory(UUID(url.rsplit('/', 1)[1]), settings).glob('.patch-*'))


async def test_body_transfer_holds_no_database_transaction(client, create_user, session_factory):
    owner = await create_user('teacher')
    url = await start(client, owner)
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def body():
        yield b'abcd'
        entered.set()
        await proceed.wait()
        yield b'efgh'

    sending = asyncio.create_task(patch(client, owner, url, body()))
    await asyncio.wait_for(entered.wait(), 5)
    try:
        async with session_factory() as db:
            count = await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'idle in transaction'"))
            assert count == 0
    finally:
        proceed.set()
    assert (await sending).status_code == 204


async def test_expiration_cancellation_and_active_session_limit(client, create_user, session_factory, monkeypatch):
    owner = await create_user('teacher')
    monkeypatch.setattr(settings, 'UPLOAD_MAX_ACTIVE_SESSIONS', 1)
    url = await start(client, owner)
    rejected = await client.post('/api/uploads', headers={**owner.headers, **TUS, 'Upload-Length': '1', 'Upload-Metadata': metadata(b'x')})
    assert rejected.status_code == 429
    async with session_factory() as db:
        await db.execute(update(UploadSession).values(expires_at=func.clock_timestamp() - timedelta(seconds=1)))
        await db.commit()
    assert (await client.head(url, headers={**owner.headers, **TUS})).status_code == 410
    assert (await client.get(url + '/status', headers=owner.headers)).json()['status'] == 'expired'
    second = await start(client, owner)
    assert (await patch(client, owner, second, b'abcd')).status_code == 204
    assert (await client.delete(second, headers={**owner.headers, **TUS})).status_code == 204
    assert (await client.delete(second, headers={**owner.headers, **TUS})).status_code == 204
    assert (await client.head(second, headers={**owner.headers, **TUS})).status_code == 410
    assert (await client.get(second + '/status', headers=owner.headers)).json()['status'] == 'cancelled'


async def test_empty_file_and_cors_headers(client, create_user):
    owner = await create_user('teacher')
    url = await start(client, owner, b'', filename='пустой.txt')
    response = await client.head(url, headers={**owner.headers, **TUS, 'Origin': settings.CORS_ORIGINS[0]})
    assert response.status_code == 200 and response.headers['upload-offset'] == '0'
    assert 'Upload-Offset' in response.headers['access-control-expose-headers']
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 200


@pytest.mark.parametrize('damage', ['missing', 'short'])
async def test_missing_confirmed_bytes_fail_instead_of_creating_a_gap(damage, client, create_user, session_factory):
    owner = await create_user('teacher')
    url = await start(client, owner)
    assert (await patch(client, owner, url, b'abcd')).status_code == 204
    part = storage.session_directory(UUID(url.rsplit('/', 1)[1]), settings) / 'data.part'
    if damage == 'missing': part.unlink()
    else: part.write_bytes(b'ab')
    assert (await client.head(url, headers={**owner.headers, **TUS})).status_code == 409
    status = (await client.get(url + '/status', headers=owner.headers)).json()
    assert status['status'] == 'failed'
    assert (await client.post(url + '/complete', headers=owner.headers)).status_code == 409
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 0


async def test_storage_space_failure_does_not_create_session(client, create_user, session_factory, monkeypatch):
    owner = await create_user('teacher')
    from collections import namedtuple
    usage = namedtuple('Usage', 'total used free')
    monkeypatch.setattr(storage.shutil, 'disk_usage', lambda path: usage(1, 1, 0))
    monkeypatch.setattr(settings, 'UPLOAD_MIN_FREE_BYTES', 1)
    response = await client.post('/api/uploads', headers={**owner.headers, **TUS,
        'Upload-Length': '1', 'Upload-Metadata': metadata(b'x')})
    assert response.status_code == 507
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(UploadSession)) == 0


async def test_upload_and_media_processing_have_separate_states(
    client, create_user, create_course_with_material, session_factory
):
    from tests.test_transcriptions import wav_bytes, attachment_path
    owner = await create_user('teacher')
    content = wav_bytes()
    url = await start(client, owner, content, filename='lesson.wav', filetype='audio/wav')
    assert (await patch(client, owner, url, content)).status_code == 204
    reply = await client.post(url + '/complete', headers=owner.headers)
    assert reply.status_code == 200, reply.text
    file_id = reply.json()['id']
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 0
    course = await create_course_with_material(owner, material_type='video', text_content=None)
    attached = await client.post(attachment_path(course), headers=owner.headers, json=[file_id])
    assert attached.status_code == 200, attached.text
    assert (await client.get(url + '/status', headers=owner.headers)).json()['status'] == 'completed'
    assert (await client.get(f'/api/files/{file_id}/transcription', headers=owner.headers)).json()['status'] == 'pending'


async def test_cancel_receipt_cannot_delete_a_registered_file(client, create_user):
    owner = await create_user('teacher')
    capabilities = await client.options('/api/uploads')
    assert set(capabilities.headers['tus-extension'].split(',')) == {'creation', 'expiration', 'checksum'}
    url = await start(client, owner)
    assert (await patch(client, owner, url, b'abcdefgh')).status_code == 204
    file = (await client.post(url + '/complete', headers=owner.headers)).json()
    assert (await client.delete(url, headers={**owner.headers, **TUS})).status_code == 409
    assert (await client.get(file['file_url'], headers=owner.headers)).content == b'abcdefgh'


async def test_disk_error_opening_lock_is_reported_without_losing_session(client, create_user, monkeypatch):
    owner = await create_user('teacher')
    url = await start(client, owner)
    original = storage.os.open

    def full_disk(path, *args, **kwargs):
        if Path(path).name == 'lock':
            raise OSError(errno.ENOSPC, 'simulated full storage')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(storage.os, 'open', full_disk)
    response = await client.head(url, headers={**owner.headers, **TUS})
    assert response.status_code == 507 and response.headers['tus-resumable'] == '1.0.0'
    monkeypatch.setattr(storage.os, 'open', original)
    assert await offset(client, owner, url) == 0

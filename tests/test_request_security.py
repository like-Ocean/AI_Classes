import asyncio
import json
import logging
from time import time
from uuid import UUID

import jwt
import pytest

from core.config import settings
from core.event_log import EventFormatter, request_id
from core.security import create_password_reset_token, decode_token


@pytest.mark.parametrize('change', [
    {'exp': None}, {'exp': 1}, {'exp': 'wrong'}, {'sub': None}, {'sub': '0'},
    {'sub': '2147483648'}, {'type': None}, {'type': 'unknown'}, {'type': 'refresh'},
])
def test_invalid_claims_are_rejected(change):
    claims = {'sub': '1', 'type': 'access', 'exp': int(time()) + 60, **change}
    token = jwt.encode({k: v for k, v in claims.items() if v is not None},
                       settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    assert decode_token(token) is None


async def test_wrong_token_types_do_not_authorize(client, create_user):
    student = await create_user('student')
    for token in (student.refresh_token, create_password_reset_token(student.id)):
        response = await client.get('/api/users/profile', headers={'Authorization': f'Bearer {token}'})
        assert response.status_code == 401
    assert (await client.get('/api/admin/tenants/1/subscription', headers=student.headers)).status_code == 403


async def test_request_logs_do_not_include_private_input(client, caplog):
    caplog.set_level(logging.INFO, logger='lotos')
    secret = 'private-value-123'
    results = await asyncio.gather(*[
        client.get('/api/users/profile?search=' + secret,
                   headers={'Authorization': 'Bearer ' + secret, 'X-Request-ID': secret})
        for _ in range(2)
    ])
    assert all(r.status_code == 401 for r in results)
    ids = {r.headers['X-Request-ID'] for r in results}
    assert len(ids) == 2 and all(UUID(i).version == 4 for i in ids)
    assert request_id.get() is None
    formatter = EventFormatter('api')
    logs = [formatter.format(r) for r in caplog.records if r.name == 'lotos']
    assert secret not in ''.join(logs)
    assert {json.loads(line)['request_id'] for line in logs} == ids


def test_library_traceback_and_arguments_are_discarded():
    record = logging.LogRecord('httpx', logging.ERROR, '', 1, 'token=%s', ('private',),
                               (ValueError, ValueError('secret'), None))
    line = EventFormatter('api').format(record)
    assert 'private' not in line and 'secret' not in line
    assert json.loads(line)['error_type'] == 'ValueError'


async def test_private_range_is_scoped_to_request_organization(client, create_user):
    admin, teacher = await create_user('admin'), await create_user('teacher')
    created = await client.post('/api/admin/tenants', headers=admin.headers,
                                json={'name': 'Школа', 'hostname': 'campus.example'})
    assert created.status_code == 201
    tenant = created.json()['id']
    member = await client.put(f'/api/admin/tenants/{tenant}/members/{teacher.id}',
                              headers=admin.headers, json={'role': 'student'})
    assert member.status_code == 200
    upload = await client.post('/api/teacher/files/upload', headers=teacher.headers,
                               files={'file': ('private.txt', b'lesson', 'text/plain')})
    assert upload.status_code == 201
    path = f"/api/files/{upload.json()['id']}/download"
    headers = {**teacher.headers, 'Host': 'campus.example', 'X-Forwarded-Host': 'localhost'}
    denied = await client.get(path, headers={**headers, 'Range': 'bytes=0-2'})
    assert denied.status_code == 404 and 'content-range' not in denied.headers
    assert (await client.post(path.replace('/download', '/document'), headers=headers)).status_code == 403
    allowed = await client.get(path, headers={**teacher.headers, 'Range': 'bytes=0-2'})
    assert allowed.status_code == 206 and allowed.content == b'les'

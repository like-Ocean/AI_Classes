import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import select, update
from core.config import settings
from models import Plan, Subscription
from tests.test_resumable_uploads import TUS, metadata, start
from tests.test_transcriptions import audio, fake_recognizer
from tests.test_lecture_summaries import ready_audio, summary_config, note
from tests.worker_support import requires_worker, worker_root

if worker_root:
    from worker.AI.ai_service import AIService
    from worker.queue import PostgresQueue
    from worker.runtime import Worker


async def subscription(client, admin, tenant=1):
    response = await client.get(f'/api/admin/tenants/{tenant}/subscription', headers=admin.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def change(client, admin, *, tenant=1, **values):
    current = await subscription(client, admin, tenant)
    response = await client.put(f'/api/admin/tenants/{tenant}/subscription', headers=admin.headers,
        json={'expected_revision': current['revision'], 'plan': current['plan'], **values})
    assert response.status_code == 200, response.text
    return response.json()


async def small_quota(session_factory, size):
    async with session_factory() as db:
        await db.execute(update(Plan).where(Plan.name == 'Pro').values(storage_limit_bytes=size))
        await db.commit()


async def tus(client, owner, data=b'12345'):
    return await client.post('/api/uploads', headers={**owner.headers, **TUS,
        'Upload-Length': str(len(data)), 'Upload-Metadata': metadata(data)})


async def multipart(client, owner, data=b'12345'):
    return await client.post('/api/teacher/files/upload', headers=owner.headers,
                             files={'file': ('source.txt', data, 'text/plain')})


async def test_selected_limits_and_privileges(client, create_user):
    admin, teacher, student = await create_user('admin'), await create_user('teacher'), await create_user('student')
    for plan, gib in [('Default', 5), ('Plus', 20), ('Pro', 50)]:
        current = await change(client, admin, plan=plan)
        assert current['status'] == 'active' and current['effective_plan'] == plan
        assert current['storage']['limit_bytes'] == gib * 1024 ** 3
        assert current['features'] == {'lecture_summaries': plan != 'Default', 'theme_versions': plan != 'Default'}
    for user in (teacher, student):
        assert (await client.get('/api/organization/subscription', headers=user.headers)).status_code == 200
        assert (await client.get('/api/admin/tenants/1/subscription', headers=user.headers)).status_code == 403
    assert (await client.get('/api/organization/subscription')).status_code == 401


@pytest.mark.parametrize('state', ['expired', 'scheduled', 'suspended'])
async def test_effective_default_without_worker_or_cron(state, client, create_user):
    admin = await create_user('admin')
    now = datetime.now(timezone.utc)
    values = {'plan': 'Plus'}
    if state == 'expired':
        values.update(starts_at=(now-timedelta(days=2)).isoformat(), ends_at=(now-timedelta(days=1)).isoformat())
    elif state == 'scheduled':
        values.update(starts_at=(now+timedelta(days=1)).isoformat())
    else:
        values['status'] = 'suspended'
    current = await change(client, admin, **values)
    assert current['status'] == state
    assert current['plan'] == 'Plus' and current['effective_plan'] == 'Default'
    assert not current['features']['lecture_summaries'] and not current['features']['theme_versions']
    assert current['storage']['limit_bytes'] == 5 * 1024 ** 3
    public = (await client.get('/api/organization')).json()
    assert public['plan'] == 'Default' and not public['features']['lecture_summaries']


async def test_renewal_and_admin_edit_conflicts(client, create_user):
    admin = await create_user('admin')
    now = datetime.now(timezone.utc)
    expired = await change(client, admin, plan='Pro', starts_at=(now-timedelta(days=2)).isoformat(),
                           ends_at=(now-timedelta(days=1)).isoformat())
    url = '/api/admin/tenants/1/subscription'
    data = {'expected_revision': expired['revision'], 'plan': 'Pro', 'ends_at': (now+timedelta(days=30)).isoformat()}
    replies = await asyncio.gather(client.put(url, headers=admin.headers, json=data),
                                    client.put(url, headers=admin.headers, json=data))
    assert sorted(result.status_code for result in replies) == [200, 409]
    active = await subscription(client, admin)
    assert active['status'] == 'active' and active['effective_plan'] == 'Pro'
    assert active['revision'] == expired['revision'] + 1


async def test_invalid_period_requires_timezone(client, create_user):
    admin = await create_user('admin')
    current = await subscription(client, admin)
    base = {'expected_revision': current['revision'], 'plan': 'Plus'}
    for fields in ({'starts_at': '2026-01-01T00:00:00'}, {'starts_at': '2026-01-02T00:00:00Z', 'ends_at': '2026-01-01T00:00:00Z'}):
        response = await client.put('/api/admin/tenants/1/subscription', headers=admin.headers, json={**base, **fields})
        assert response.status_code == 422
    assert (await subscription(client, admin))['revision'] == current['revision']


@pytest.mark.parametrize('kinds', [('tus', 'tus'), ('tus', 'multipart'), ('multipart', 'multipart')])
async def test_organization_quota_serializes_different_users(kinds, client, create_user, session_factory):
    await small_quota(session_factory, 8)
    users = [await create_user('teacher'), await create_user('teacher')]
    methods = {'tus': tus, 'multipart': multipart}
    responses = await asyncio.gather(*(methods[kind](client, owner) for kind, owner in zip(kinds, users)))
    assert sorted(response.status_code for response in responses) == [201, 413]
    error = next(response.json()['detail'] for response in responses if response.status_code == 413)
    assert error['code'] == 'organization_quota_exceeded'
    admin = await create_user('admin')
    usage = (await subscription(client, admin))['storage']
    assert usage['used_bytes'] + usage['reserved_bytes'] == 5


async def test_reservation_completion_and_cancel_are_accounted_once(client, create_user, session_factory):
    admin, teacher = await create_user('admin'), await create_user('teacher')
    await small_quota(session_factory, 8)
    url = await start(client, teacher, b'12345678')
    usage = (await subscription(client, admin))['storage']
    assert usage['used_bytes'] == 0 and usage['reserved_bytes'] == 8
    assert (await multipart(client, teacher)).status_code == 413
    assert (await client.delete(url, headers={**teacher.headers, **TUS})).status_code == 204
    assert (await subscription(client, admin))['storage']['reserved_bytes'] == 0
    file = await multipart(client, teacher)
    assert file.status_code == 201
    assert (await multipart(client, teacher)).json()['id'] == file.json()['id']
    assert (await subscription(client, admin))['storage']['used_bytes'] == 5


async def test_expiration_keeps_existing_materials_and_reservations(client, create_user, session_factory):
    admin, teacher = await create_user('admin'), await create_user('teacher')
    file = (await multipart(client, teacher)).json()
    url = await start(client, teacher, b'abcdefgh')
    now = datetime.now(timezone.utc)
    await change(client, admin, starts_at=(now-timedelta(days=2)).isoformat(), ends_at=(now-timedelta(days=1)).isoformat())
    usage = (await subscription(client, admin))['storage']
    assert usage['used_bytes'] == 5 and usage['reserved_bytes'] == 8
    assert (await client.get(file['file_url'], headers=teacher.headers)).content == b'12345'
    patched = await client.patch(url, headers={**teacher.headers, **TUS,
        'Content-Type': 'application/offset+octet-stream', 'Upload-Offset': '0'}, content=b'abcdefgh')
    assert patched.status_code == 204
    assert (await client.post(url+'/complete', headers=teacher.headers)).status_code == 200
    usage = (await subscription(client, admin))['storage']
    assert usage['used_bytes'] == 13 and usage['reserved_bytes'] == 0


async def test_different_organizations_have_independent_usage(client, create_user, session_factory):
    admin, teacher = await create_user('admin'), await create_user('teacher')
    org = await client.post('/api/admin/tenants', headers=admin.headers, json={'name': 'Other', 'hostname': 'other.example'})
    tenant = org.json()['id']
    assert (await client.put(f'/api/admin/tenants/{tenant}/members/{teacher.id}', headers=admin.headers,
                             json={'role': 'teacher'})).status_code == 200
    assert (await multipart(client, teacher)).status_code == 201
    await change(client, admin, tenant=tenant, plan='Plus', status='suspended')
    assert (await subscription(client, admin))['storage']['used_bytes'] == 5
    assert (await subscription(client, admin, tenant))['storage']['used_bytes'] == 0
    other = {**teacher.headers, 'Host': 'other.example'}
    assert (await client.get('/api/organization/subscription', headers=other)).json()['tenant_id'] == tenant
    assert (await client.get('/api/admin/tenants/1/subscription', headers=other)).status_code == 403


@requires_worker
async def test_running_summary_finishes_after_suspension(ready_audio, client, create_user, session_factory, monkeypatch):
    teacher, _, file_id, _ = ready_audio
    admin = await create_user('admin')
    queued = await client.post(f'/api/files/{file_id}/summary', headers=teacher.headers)
    assert queued.status_code == 202, queued.text
    async def summarize(self, data, **kwargs):
        await change(client, admin, status='suspended')
        return note(data, kwargs.get('combine', False))
    monkeypatch.setattr(AIService, 'summarize_lecture', summarize)
    queue = PostgresQueue(session_factory, 'subscription-worker')
    await asyncio.wait_for(Worker(queue).execute(await queue.claim(('lecture.summary',))), 15)
    result = await client.get(f"/api/jobs/{queued.json()['task_id']}", headers=teacher.headers)
    assert result.json()['status'] == 'done', result.text
    assert (await client.get(f'/api/files/{file_id}/summary/result', headers=teacher.headers)).status_code == 200
    assert (await client.post(f'/api/files/{file_id}/summary', headers=teacher.headers)).status_code == 403


async def test_downgrade_blocks_new_bytes_but_finishes_reserved_upload(client, create_user, session_factory):
    admin, teacher = await create_user('admin'), await create_user('teacher')
    async with session_factory() as db:
        await db.execute(update(Plan).where(Plan.name == 'Default').values(storage_limit_bytes=6))
        await db.execute(update(Plan).where(Plan.name == 'Pro').values(storage_limit_bytes=20))
        await db.commit()
    file = (await multipart(client, teacher)).json()
    url = await start(client, teacher, b'abcde')
    await change(client, admin, plan='Default')
    usage = (await subscription(client, admin))['storage']
    assert usage['over_quota'] and usage['available_bytes'] == 0
    denied = await multipart(client, teacher, b'x')
    assert denied.status_code == 413 and denied.json()['detail']['code'] == 'organization_quota_exceeded'
    assert (await client.get(file['file_url'], headers=teacher.headers)).content == b'12345'
    assert (await client.patch(url, content=b'abcde', headers={**teacher.headers, **TUS,
        'Upload-Offset': '0', 'Content-Type': 'application/offset+octet-stream'})).status_code == 204
    assert (await client.post(url+'/complete', headers=teacher.headers)).status_code == 200
    usage = (await subscription(client, admin))['storage']
    assert usage['used_bytes'] == 10 and usage['reserved_bytes'] == 0 and usage['over_quota']
    assert (await multipart(client, teacher)).json()['id'] == file['id']


async def test_legacy_plan_assignment_preserves_period_and_invalidates_revision(client, create_user):
    admin = await create_user('admin')
    now = datetime.now(timezone.utc)
    expired = await change(client, admin, plan='Plus', starts_at=(now-timedelta(days=2)).isoformat(),
                           ends_at=(now-timedelta(days=1)).isoformat())
    result = await client.put('/api/admin/tenants/1/plan', headers=admin.headers, json={'plan': 'Pro'})
    assert result.status_code == 200
    current = await subscription(client, admin)
    assert current['plan'] == 'Pro' and current['effective_plan'] == 'Default'
    assert current['ends_at'] == expired['ends_at'] and current['revision'] == expired['revision'] + 1
    assert current['updated_by'] == admin.id

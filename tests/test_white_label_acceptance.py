from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_course_versions import lesson, open_draft, publish, save
from tests.test_subscriptions import change


PALETTE = {'primary': '#000000', 'background': '#FFFFFF', 'accent': '#111111'}


@pytest.mark.parametrize('state', ['expired', 'suspended', 'scheduled'])
async def test_subscription_change_between_save_and_publish_is_atomic(state, client, create_user):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    draft = (await client.post('/api/course-drafts', headers=teacher.headers,
                               json={'title': 'Курс до публикации'})).json()
    cid = draft['course_id']
    draft['content']['modules'] = [lesson()]
    draft['content']['theme'] = {'palette': PALETTE}
    saved = await save(client, teacher, cid, draft)
    assert saved.status_code == 200, saved.text
    saved = saved.json()
    now = datetime.now(timezone.utc)
    period = {'status': 'suspended'}
    if state == 'expired':
        period = {'starts_at': (now-timedelta(days=2)).isoformat(),
                  'ends_at': (now-timedelta(days=1)).isoformat()}
    elif state == 'scheduled':
        period = {'starts_at': (now+timedelta(days=1)).isoformat()}
    await change(client, admin, plan='Plus', **period)

    denied = await publish(client, admin, cid, saved['revision'])
    assert denied.status_code == 403, denied.text
    assert denied.json()['detail']['feature'] == 'theme_versions'
    assert (await open_draft(client, teacher, cid)) == saved
    assert (await client.get(f'/api/courses/{cid}/versions', headers=teacher.headers)).json() == []
    assert (await client.get(f'/api/public/courses/{cid}')).status_code == 404

    await change(client, admin, plan='Plus', status='active',
                 starts_at=(now-timedelta(days=1)).isoformat(), ends_at=(now+timedelta(days=30)).isoformat())
    released = await publish(client, admin, cid, saved['revision'])
    assert released.status_code == 201, released.text
    assert released.json()['number'] == 1
    assert (await client.get(f'/api/courses/{cid}/theme')).json()['palette'] == PALETTE


async def test_expired_subscription_keeps_theme_and_editorial_publication_but_blocks_theme_restore(
        client, create_user):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    draft = (await client.post('/api/course-drafts', headers=teacher.headers,
                               json={'title': 'Опубликованный курс'})).json()
    cid = draft['course_id']
    draft['content']['modules'] = [lesson()]
    draft['content']['theme'] = {'palette': PALETTE}
    saved = (await save(client, teacher, cid, draft)).json()
    first = await publish(client, admin, cid, saved['revision'])
    assert first.status_code == 201, first.text
    now = datetime.now(timezone.utc)
    await change(client, admin, plan='Plus', starts_at=(now-timedelta(days=2)).isoformat(),
                 ends_at=(now-timedelta(days=1)).isoformat())
    draft = await open_draft(client, teacher, cid)
    draft['content']['title'] = 'Исправленное название'
    saved = await save(client, teacher, cid, draft)
    assert saved.status_code == 200, saved.text
    saved = saved.json()
    assert (await publish(client, admin, cid, saved['revision'])).status_code == 201
    current = await open_draft(client, teacher, cid)
    response = await client.post(f"/api/courses/{cid}/versions/{first.json()['id']}/restore-theme",
                                 headers=teacher.headers, json={'expected_revision': current['revision']})
    assert response.status_code == 403, response.text
    assert (await open_draft(client, teacher, cid)) == current
    assert (await client.get(f'/api/public/courses/{cid}')).json()['title'] == 'Исправленное название'
    assert (await client.get(f'/api/courses/{cid}/theme')).json()['palette'] == PALETTE

    await change(client, admin, plan='Plus', ends_at=(now+timedelta(days=30)).isoformat())
    restored = await client.post(f"/api/courses/{cid}/versions/{first.json()['id']}/restore-theme",
                                 headers=teacher.headers, json={'expected_revision': current['revision']})
    assert restored.status_code == 200, restored.text
    assert restored.json()['revision'] == current['revision'] + 1


async def test_plan_from_another_domain_does_not_allow_theme_changes(client, create_user):
    teacher, admin = await create_user('teacher'), await create_user('admin')
    created = await client.post('/api/admin/tenants', headers=admin.headers,
                                json={'name': 'Школа Default', 'hostname': 'default.example'})
    assert created.status_code == 201
    tenant = created.json()['id']
    assert (await client.put(f'/api/admin/tenants/{tenant}/members/{teacher.id}', headers=admin.headers,
                             json={'role': 'teacher'})).status_code == 200
    headers = {**teacher.headers, 'Host': 'default.example'}
    draft = (await client.post('/api/course-drafts', headers=headers, json={'title': 'Другой домен'})).json()
    content = deepcopy(draft['content'])
    content['modules'] = [lesson()]
    content['theme'] = {'palette': PALETTE}
    url = f"/api/courses/{draft['course_id']}/draft"
    denied = await client.put(url, headers=headers,
                              json={'expected_revision': draft['revision'], 'content': content})
    assert denied.status_code == 403, denied.text
    assert (await client.get(url, headers=headers)).json() == draft
    assert (await client.get('/api/organization/subscription', headers=teacher.headers)).json()['effective_plan'] == 'Pro'
    assert (await client.get('/api/organization/subscription', headers=headers)).json()['effective_plan'] == 'Default'

    await change(client, admin, tenant=tenant, plan='Plus')
    allowed = await client.put(url, headers=headers,
                               json={'expected_revision': draft['revision'], 'content': content})
    assert allowed.status_code == 200, allowed.text
    assert (await client.get(url, headers=teacher.headers)).status_code == 404

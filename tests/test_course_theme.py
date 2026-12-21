import asyncio
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import delete, func, select

from helpers.course_theme.course_theme_helper import contrast_ratio
from models import Course, CourseEditor, CourseTheme, File, Role, User
from models.common import RoleType

PALETTE = {'primary': '#1d4ed8', 'background': '#ffffff', 'accent': '#7e22ce'}
DARK = {'primary': '#FFFFFF', 'background': '#000000', 'accent': '#FFFF00'}


async def setup_course(create_user, create_course_with_material):
    teacher = await create_user('teacher')
    course = await create_course_with_material(teacher)
    return teacher, course, f'/api/courses/{course.course_id}/theme'


async def test_existing_course_has_defaults_without_database_write(
    client, db_session, create_user, create_course_with_material
):
    _, course, url = await setup_course(create_user, create_course_with_material)
    response = await client.get(url)
    assert response.status_code == 200
    data = response.json()
    assert data['is_default'] and data['schema_version'] == 1
    assert data['logo_url'] is None and data['updated_at'] is None
    assert data['course_id'] == course.course_id
    assert await db_session.get(CourseTheme, course.course_id) is None
    for name, color in data['palette'].items():
        assert contrast_ratio(color, data['text_colors'][name]) >= 4.5


async def test_owner_saves_normalized_palette_and_resets(
    client, db_session, create_user, create_course_with_material
):
    teacher, course, url = await setup_course(create_user, create_course_with_material)
    response = await client.put(url, json={'palette': PALETTE}, headers=teacher.headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert not data['is_default']
    assert data['palette'] == {key: value.upper() for key, value in PALETTE.items()}
    assert data['updated_by'] == teacher.id and data['updated_at'].endswith('Z')
    assert (await client.get(url)).json() == data
    reset = await client.delete(url, headers=teacher.headers)
    assert reset.status_code == 200 and reset.json()['is_default']
    assert await db_session.get(CourseTheme, course.course_id) is None
    assert (await client.delete(url, headers=teacher.headers)).status_code == 200


async def test_admin_and_active_editor_can_update(
    client, db_session, create_user, create_course_with_material
):
    owner, course, url = await setup_course(create_user, create_course_with_material)
    admin = await create_user('admin')
    editor = await create_user('teacher')
    db_session.add(CourseEditor(course_id=course.course_id, user_id=editor.id, granted_by=owner.id))
    await db_session.commit()
    for user in (admin, editor):
        response = await client.put(url, json={'palette': DARK}, headers=user.headers)
        assert response.status_code == 200, response.text
        assert response.json()['updated_by'] == user.id
    await db_session.execute(delete(CourseEditor).where(CourseEditor.user_id == editor.id))
    await db_session.commit()
    assert (await client.put(url, json={'palette': PALETTE}, headers=editor.headers)).status_code == 403
    assert (await client.delete(url, headers=editor.headers)).status_code == 403


async def test_foreign_teacher_and_student_cannot_modify(
    client, create_user, create_course_with_material
):
    _, _, url = await setup_course(create_user, create_course_with_material)
    for role in ('student', 'teacher'):
        user = await create_user(role)
        assert (await client.put(url, json={'palette': PALETTE}, headers=user.headers)).status_code == 403
        assert (await client.delete(url, headers=user.headers)).status_code == 403
    assert (await client.put(url, json={'palette': PALETTE})).status_code == 401
    assert (await client.delete(url)).status_code == 401


async def test_demoted_owner_cannot_modify(client, db_session, create_user, create_course_with_material):
    teacher, _, url = await setup_course(create_user, create_course_with_material)
    user = await db_session.get(User, teacher.id)
    user.role_id = await db_session.scalar(select(Role.id).where(Role.name == RoleType.student))
    await db_session.commit()
    assert (await client.put(url, json={'palette': PALETTE}, headers=teacher.headers)).status_code == 403


@pytest.mark.parametrize('payload', [
    {'palette': {'primary': 'red'}}, {'palette': {'primary': '#FFF'}},
    {'palette': {'primary': 'url(https://example.com)'}},
    {'palette': {'primary': '#FFFFFF'}}, {'palette': {'accent': '#EEEEEE'}},
    {'palette': {'primary': '#777777'}},
    {'palette': {'text': '#000000'}}, {'palette': None},
    {'palette': PALETTE, 'schema_version': 2}, {'palette': PALETTE, 'schema_version': True},
    {'palette': PALETTE, 'logo_url': 'https://example.com/logo.svg'},
    {'palette': PALETTE, 'logo_file_id': -1},
])
async def test_invalid_theme_is_not_saved(payload, client, db_session, create_user, create_course_with_material):
    teacher, course, url = await setup_course(create_user, create_course_with_material)
    result = await client.put(url, json=payload, headers=teacher.headers)
    assert result.status_code == 422, result.text
    assert await db_session.get(CourseTheme, course.course_id) is None


async def test_contrast_threshold_not_rounded(client, create_user, create_course_with_material):
    teacher, _, url = await setup_course(create_user, create_course_with_material)
    response = await client.put(url, json={'palette': {**PALETTE, 'primary': '#767676'}}, headers=teacher.headers)
    assert response.status_code == 200, response.text


async def test_missing_course_is_404(client, create_user):
    admin = await create_user('admin')
    url = '/api/courses/999999/theme'
    assert (await client.get(url)).status_code == 404
    assert (await client.put(url, json={'palette': PALETTE}, headers=admin.headers)).status_code == 404
    assert (await client.delete(url, headers=admin.headers)).status_code == 404


def png_bytes():
    buffer = BytesIO()
    Image.new('RGB', (8, 8), 'blue').save(buffer, format='PNG')
    return buffer.getvalue()


async def upload(client, user, content, filename='logo.png', mime='image/png'):
    result = await client.post('/api/teacher/files/upload', headers=user.headers,
                              files={'file': (filename, content, mime)})
    assert result.status_code == 201, result.text
    return result.json()['id']


async def test_managed_logo_is_public_only_after_selection(
    client, db_session, create_user, create_course_with_material
):
    teacher, course, url = await setup_course(create_user, create_course_with_material)
    image = png_bytes()
    file_id = await upload(client, teacher, image, mime='text/html')
    assert (await client.get(f'/api/files/{file_id}/download')).status_code == 401
    assert (await client.get(f'{url}/logo')).status_code == 404
    saved = await client.put(url, json={'palette': PALETTE, 'logo_file_id': file_id}, headers=teacher.headers)
    assert saved.status_code == 200, saved.text
    logo = await client.get(saved.json()['logo_url'])
    assert logo.status_code == 200 and logo.content == image
    assert logo.headers['content-type'] == 'image/png'
    assert logo.headers['x-content-type-options'] == 'nosniff'
    await client.delete(url, headers=teacher.headers)
    assert (await client.get(f'{url}/logo')).status_code == 404
    assert await db_session.get(File, file_id) is not None


@pytest.mark.parametrize('content', [b'<svg onload="evil()"></svg>', b'not an image', b'x' * (5 * 1024 * 1024 + 1)])
async def test_invalid_logo_rejected(content, client, create_user, create_course_with_material):
    teacher, _, url = await setup_course(create_user, create_course_with_material)
    file_id = await upload(client, teacher, content)
    saved = await client.put(url, json={'palette': PALETTE, 'logo_file_id': file_id}, headers=teacher.headers)
    assert saved.status_code == 422, saved.text


async def test_editor_can_keep_only_the_current_course_logo(
    client, db_session, create_user, create_course_with_material
):
    owner, course, url = await setup_course(create_user, create_course_with_material)
    editor = await create_user('teacher')
    db_session.add(CourseEditor(course_id=course.course_id, user_id=editor.id, granted_by=owner.id))
    await db_session.commit()
    logo = await upload(client, owner, png_bytes())
    payload = {'palette': PALETTE, 'logo_file_id': logo}
    assert (await client.put(url, json=payload, headers=owner.headers)).status_code == 200

    payload['palette'] = DARK
    saved = await client.put(url, json=payload, headers=editor.headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()['palette'] == DARK
    assert saved.json()['logo_file_id'] == logo

    other = await create_course_with_material(editor)
    other_url = f'/api/courses/{other.course_id}/theme'
    assert (await client.put(other_url, json=payload, headers=editor.headers)).status_code == 403
    assert (await client.delete(url, headers=owner.headers)).status_code == 200
    assert (await client.put(url, json=payload, headers=editor.headers)).status_code == 403


async def test_foreign_logo_cannot_be_published(client, create_user, create_course_with_material):
    teacher, _, url = await setup_course(create_user, create_course_with_material)
    other = await create_user('teacher')
    file_id = await upload(client, other, png_bytes())
    saved = await client.put(url, json={'palette': PALETTE, 'logo_file_id': file_id}, headers=teacher.headers)
    assert saved.status_code == 403
    assert (await client.put(url, json={'palette': PALETTE, 'logo_file_id': 99999}, headers=teacher.headers)).status_code == 404


async def test_concurrent_updates_keep_single_theme(client, db_session, create_user, create_course_with_material):
    teacher, course, url = await setup_course(create_user, create_course_with_material)
    results = await asyncio.gather(*[
        client.put(url, json={'palette': palette}, headers=teacher.headers) for palette in (PALETTE, DARK)
    ])
    assert all(result.status_code == 200 for result in results)
    assert await db_session.scalar(select(func.count()).select_from(CourseTheme)) == 1
    current = (await client.get(url)).json()
    assert current['palette'] in [{key: value.upper() for key, value in PALETTE.items()}, DARK]
    await db_session.execute(delete(Course).where(Course.id == course.course_id))
    await db_session.commit()
    assert await db_session.get(CourseTheme, course.course_id) is None
    assert (await client.get(url)).status_code == 404

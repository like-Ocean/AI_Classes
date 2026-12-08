from sqlalchemy import select

from models import RefreshToken
from tests.helpers import DEFAULT_PASSWORD

REGISTER_PAYLOAD = {
    "email": "new.student@example.com",
    "password": DEFAULT_PASSWORD,
    "first_name": "New",
    "last_name": "Student",
}


async def _register_and_login(client) -> dict:
    registered = await client.post("/api/auth/register", json=REGISTER_PAYLOAD)
    assert registered.status_code == 201, registered.text
    login = await client.post(
        "/api/auth/login",
        json={"email": REGISTER_PAYLOAD["email"], "password": DEFAULT_PASSWORD},
    )
    assert login.status_code == 200, login.text
    return login.json()


async def test_register_duplicate_email_rejected(client):
    first = await client.post("/api/auth/register", json=REGISTER_PAYLOAD)
    second = await client.post("/api/auth/register", json=REGISTER_PAYLOAD)

    assert first.status_code == 201
    assert second.status_code == 400


async def test_login_with_wrong_password_returns_401(client):
    await client.post("/api/auth/register", json=REGISTER_PAYLOAD)

    response = await client.post(
        "/api/auth/login",
        json={"email": REGISTER_PAYLOAD["email"], "password": "wrong-password"},
    )

    assert response.status_code == 401


async def test_register_login_refresh_returns_new_refresh_token(client):
    tokens = await _register_and_login(client)

    refreshed = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )

    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["refresh_token"] != tokens["refresh_token"]
    assert body["access_token"]

    me = await client.get(
        "/api/students/courses",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert me.status_code == 200


async def test_old_refresh_token_is_rejected_after_rotation(client):
    tokens = await _register_and_login(client)
    first = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert first.status_code == 200

    replay = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )

    assert replay.status_code == 401


async def test_refresh_token_reuse_revokes_all_user_tokens(client, db_session):
    tokens = await _register_and_login(client)
    rotated = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    new_refresh = rotated.json()["refresh_token"]

    reuse = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert reuse.status_code == 401

    legit_after_reuse = await client.post(
        "/api/auth/refresh", json={"refresh_token": new_refresh}
    )
    assert legit_after_reuse.status_code == 401

    stored = (await db_session.scalars(select(RefreshToken))).all()
    assert len(stored) == 2
    assert all(token.is_revoked for token in stored)


async def test_access_token_cannot_be_used_as_refresh_token(client):
    tokens = await _register_and_login(client)

    response = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["access_token"]}
    )

    assert response.status_code == 401


async def test_logout_revokes_refresh_token(client, db_session):
    tokens = await _register_and_login(client)

    logout = await client.post(
        "/api/auth/logout", json={"refresh_token": tokens["refresh_token"]}
    )
    assert logout.status_code == 200

    stored = await db_session.scalar(
        select(RefreshToken).where(RefreshToken.token == tokens["refresh_token"])
    )
    assert stored is not None and stored.is_revoked is True

    refresh_after_logout = await client.post(
        "/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refresh_after_logout.status_code == 401


async def test_protected_endpoint_requires_token(client):
    response = await client.get("/api/students/courses")

    assert response.status_code == 401


async def test_concurrent_refresh_issues_only_one_successor(client, db_session):
    import asyncio
    from sqlalchemy import func

    tokens = await _register_and_login(client)
    responses = await asyncio.gather(*[
        client.post('/api/auth/refresh', json={'refresh_token': tokens['refresh_token']})
        for _ in range(2)
    ])
    assert sorted(r.status_code for r in responses) == [200, 401]
    assert await db_session.scalar(select(func.count()).select_from(RefreshToken)) == 2
    stored = (await db_session.scalars(select(RefreshToken))).all()
    assert all(t.is_revoked for t in stored)

"""Authentication and invite-code acceptance tests for the platform API."""

import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from platform_app.main import create_app


BOT_TOKEN = "123456789:TEST_MASTER_TOKEN"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("platform_app.master_bot.MasterBot.start", lambda self: None)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://platform.example")
    monkeypatch.setenv("MASTER_ENCRYPTION_KEY", "11" * 32)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-with-sufficient-entropy")
    monkeypatch.setenv("MASTER_BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setenv("ADMIN_INIT_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_INIT_PASSWORD", "initial-admin-password")
    monkeypatch.setenv("DEFAULT_REGISTRATION_MODE", "invite_only")
    with TestClient(create_app()) as test_client:
        yield test_client


def _tma_init_data(user_id=456, start_param=None, auth_date=None):
    data = {
        "query_id": "AAEAAAE",
        "user": json.dumps(
            {"id": user_id, "first_name": "Tess", "last_name": "User",
             "username": "tess"},
            separators=(",", ":"),
        ),
        "auth_date": str(auth_date or int(time.time())),
    }
    if start_param:
        data["start_param"] = start_param
    check = chr(10).join(f"{key}={value}" for key, value in sorted(data.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def _widget_data(user_id=456, auth_date=None):
    data = {
        "id": user_id,
        "first_name": "Tess",
        "last_name": "User",
        "username": "tess",
        "auth_date": auth_date or int(time.time()),
    }
    check = chr(10).join(f"{key}={data[key]}" for key in sorted(data))
    secret = hashlib.sha256(BOT_TOKEN.encode()).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return data


def _admin_token(client):
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "initial-admin-password"},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_widget_domain_status_recovers_after_binding_and_uses_public_host(client, monkeypatch):
    from platform_app.db import connection, set_platform_setting
    import httpx

    path = '/api/auth/widget-status'
    calls = []
    with connection() as conn:
        set_platform_setting(conn, 'master_bot_username', 'example_bot')
        conn.commit()

    def widget(url, **kwargs):
        calls.append((url, kwargs['params']['origin']))
        return httpx.Response(200, text='Bot domain invalid' if len(calls) == 1 else '<html>Login</html>')

    monkeypatch.setattr(httpx, 'get', widget)
    assert client.get(path, headers={'Host': 'other.example'}).raise_for_status().json() == {'available': False}
    assert client.get(path).json() == {'available': False}
    assert calls == [('https://oauth.telegram.org/embed/example_bot', 'https://platform.example')]
    monkeypatch.setattr('platform_app.master_bot.WIDGET_CACHE_SECONDS', 0)
    assert client.get(path).json() == {'available': True}
    assert len(calls) == 2


def test_widget_probe_unavailable_keeps_login_and_mini_app_config(client, monkeypatch):
    from platform_app.db import connection, set_platform_setting
    import httpx

    with connection() as conn:
        set_platform_setting(conn, 'master_bot_username', 'example_bot')
        conn.commit()

    def unavailable(*args, **kwargs):
        raise httpx.ConnectTimeout('Timed out')

    monkeypatch.setattr(httpx, 'get', unavailable)
    assert client.get('/api/auth/widget-status').raise_for_status().json() == {'available': False}
    assert client.get('/api/auth/public-config').json()['master_bot_username'] == 'example_bot'
    assert _admin_token(client)


def test_last_active_administrator_is_preserved(client):
    client.headers["Authorization"] = f"Bearer {_admin_token(client)}"
    user_id = client.get("/api/auth/me").json()["id"]
    for change in ({"role": "user"}, {"is_active": False}):
        assert client.put(f"/api/admin/users/{user_id}", json=change).status_code == 409
    assert client.get("/api/admin/users").status_code == 200


def test_telegram_link_and_unlink_require_a_working_web_login(client):
    client.headers["Authorization"] = f"Bearer {_admin_token(client)}"
    client.put("/api/admin/settings", json={"registration_mode": "open"})
    link = client.post("/api/auth/bind-tg", json={"tg_data": _widget_data()})
    assert link.json()["tg_user_id"] == 456
    assert client.post("/api/auth/bind-tg", json={"tg_data": _widget_data(789)}).status_code == 409
    path = "/api/auth/unbind-tg"
    assert client.post(path, json={"current_password": "wrong"}).status_code == 403
    assert client.get("/api/auth/me").json()["tg_user_id"] == 456
    import os
    result = client.post(path, json={"current_password": os.environ["ADMIN_INIT_PASSWORD"]})
    assert result.status_code == 200 and result.json()["tg_user_id"] is None
    login = client.post("/api/auth/tma", json={"init_data": _tma_init_data()}).json()
    assert login["user"]["role"] == "user"
    client.headers["Authorization"] = f"Bearer {login['access_token']}"
    assert client.post(path, json={"current_password": ""}).status_code == 409


def test_tma_and_widget_authenticate_the_same_user_and_consume_invite_once(client):
    admin_token = _admin_token(client)
    invite_response = client.post(
        "/api/admin/invites",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"count": 1, "max_uses": 1, "note": "TMA test"},
    )
    assert invite_response.status_code == 201, invite_response.text
    invite = invite_response.json()[0]["code"]

    missing_invite = client.post(
        "/api/auth/tma", json={"init_data": _tma_init_data(user_id=987)}
    )
    assert missing_invite.status_code == 428
    assert missing_invite.json()["detail"] == "INVITE_REQUIRED"

    tma_response = client.post(
        "/api/auth/tma",
        json={"init_data": _tma_init_data(start_param=f"inv_{invite}")},
    )
    assert tma_response.status_code == 200, tma_response.text
    tma_user_id = tma_response.json()["user"]["id"]

    widget_response = client.post(
        "/api/auth/tg-widget", json={"tg_data": _widget_data()}
    )
    assert widget_response.status_code == 200, widget_response.text
    assert widget_response.json()["user"]["id"] == tma_user_id

    invites = client.get(
        "/api/admin/invites", headers={"Authorization": f"Bearer {admin_token}"}
    ).json()
    stored = next(row for row in invites if row["code"] == invite)
    assert stored["used_count"] == 1


def test_telegram_login_preserves_the_saved_platform_display_name(client):
    headers = {"Authorization": f"Bearer {_admin_token(client)}"}
    client.put("/api/auth/profile", headers=headers, json={"display_name": "Support desk"}).raise_for_status()
    client.post("/api/auth/bind-tg", headers=headers, json={"tg_data": _widget_data()}).raise_for_status()
    mini = client.post("/api/auth/tma", json={"init_data": _tma_init_data()}).raise_for_status().json()
    widget = client.post("/api/auth/tg-widget", json={"tg_data": _widget_data()}).raise_for_status().json()
    assert mini["user"]["display_name"] == widget["user"]["display_name"] == "Support desk"


def test_blank_display_names_cannot_hide_accounts(client):
    headers = {"Authorization": f"Bearer {_admin_token(client)}"}
    result = client.put("/api/auth/profile", headers=headers, json={"display_name": "  "})
    assert result.status_code == 422
    client.put("/api/admin/settings", headers=headers, json={"registration_mode": "open"}).raise_for_status()
    user = client.post("/api/auth/register", json={
        "username": "support", "password": "v" * 14, "display_name": "   "}).raise_for_status().json()["user"]
    assert user["display_name"] == "support"


def test_invalid_invite_can_be_replaced_without_reopening_telegram(client):
    headers = {"Authorization": f"Bearer {_admin_token(client)}"}
    created = client.post("/api/admin/invites", headers=headers, json={"count": 1}).json()[0]
    body = {"init_data": _tma_init_data(888, start_param="inv_INV-EXPIRED")}
    rejected = client.post("/api/auth/tma", json=body)
    assert rejected.status_code == 403 and rejected.headers["X-BetterForward-Error"] == "INVITE_INVALID"
    assert client.post("/api/auth/tma", json={**body, "invite_code": created["code"]}).status_code == 200
    used = client.post("/api/auth/tg-widget", json={"tg_data": _widget_data(999), "invite_code": created["code"]})
    assert used.status_code == 403 and used.headers["X-BetterForward-Error"] == "INVITE_INVALID"
    client.put("/api/admin/settings", headers=headers, json={"registration_mode": "closed"}).raise_for_status()
    closed = client.post("/api/auth/tma", json={"init_data": _tma_init_data(999)})
    assert closed.status_code == 403 and "X-BetterForward-Error" not in closed.headers


def test_concurrent_tma_registration_cannot_overspend_invite(client):
    headers = {"Authorization": f"Bearer {_admin_token(client)}"}
    invite = client.post("/api/admin/invites", headers=headers, json={"max_uses": 2}).json()[0]

    def register(user_id):
        return client.post("/api/auth/tma", json={
            "init_data": _tma_init_data(user_id), "invite_code": invite["code"]}).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(register, range(701, 707)))
    assert sorted(outcomes) == [200, 200, 403, 403, 403, 403]
    assert client.get("/api/admin/invites", headers=headers).json()[0]["used_count"] == 2
    assert len(client.get("/api/admin/users", headers=headers).json()) == 3


def test_tampered_and_expired_telegram_signatures_are_rejected(client):
    tampered = _tma_init_data(user_id=222).replace("Tess", "Eve")
    response = client.post("/api/auth/tma", json={"init_data": tampered})
    assert response.status_code == 401

    expired = client.post(
        "/api/auth/tg-widget",
        json={"tg_data": _widget_data(user_id=333, auth_date=int(time.time()) - 90000)},
    )
    assert expired.status_code == 401


@pytest.mark.parametrize("path,body", [
    ("tma", {"init_data": "auth_date=1&hash=无效"}),
    ("tg-widget", {"tg_data": {"hash": "无效"}}),
])
def test_malformed_telegram_signatures_are_login_errors(client, path, body):
    assert client.post("/api/auth/" + path, json=body).status_code == 401


def test_request_validation_does_not_echo_private_fields(client):
    headers = {"Authorization": f"Bearer {_admin_token(client)}"}
    for path, body in [
        ("/api/bots", {"token": "42:abcd"}),
        ("/api/auth/register", {"username": "short", "password": "x" * 6}),
        ("/api/auth/login", {"password": "y" * 20}),
    ]:
        response = client.post(path, json=body, headers=headers)
        assert response.status_code == 422
        assert response.json()["detail"][0]["msg"]
        assert (body.get("token") or body["password"]) not in response.text


def test_disabled_accounts_lose_access_to_protected_routes(client):
    admin_token = _admin_token(client)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    created = client.post(
        "/api/admin/users",
        headers=admin_headers,
        json={
            "username": "blocked-user",
            "password": "test-user-password",
            "display_name": "Blocked User",
        },
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]

    login = client.post(
        "/api/auth/login",
        json={"username": "blocked-user", "password": "test-user-password"},
    )
    user_token = login.json()["access_token"]
    disabled = client.put(
        f"/api/admin/users/{user_id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert disabled.status_code == 200, disabled.text

    response = client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {user_token}"}
    )
    assert response.status_code == 403

"""Exercise first boot and recovery with persistent Compose credentials."""

import os
import secrets
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from telebot import TeleBot

from platform_app.main import create_app
from platform_app.security import decrypt_bot_token, encrypt_bot_token


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('BF_SECRETS_DIR', str(tmp_path / 'secrets'))
    monkeypatch.setenv('PUBLIC_BASE_URL', 'https://panel.example.org')
    monkeypatch.setenv('ADMIN_INIT_USERNAME', 'admin')
    for key in ('MASTER_ENCRYPTION_KEY', 'JWT_SECRET_KEY', 'MASTER_BOT_TOKEN', 'ADMIN_INIT_PASSWORD'):
        monkeypatch.delenv(key, raising=False)
    return tmp_path / 'secrets'


@pytest.mark.parametrize('address', ['', 'http://localhost:8080'])
def test_direct_http_login_works_and_explains_webhook_setup(deployment, monkeypatch, address):
    monkeypatch.setenv('PUBLIC_BASE_URL', address)
    monkeypatch.setenv('MASTER_BOT_TOKEN', '123456:TEST_MASTER')
    monkeypatch.setattr(TeleBot, 'get_me', lambda self: pytest.fail('Telegram contacted before HTTPS setup'))
    with TestClient(create_app()) as client:
        password = (deployment / 'initial-admin-password').read_text().strip()
        login = client.post('/api/auth/login', json={'username': 'admin', 'password': password})
        client.headers['Authorization'] = 'Bearer ' + login.raise_for_status().json()['access_token']
        config = client.get('/api/auth/public-config').json()
        assert config['telegram_https_configured'] is False
        assert config['tg_login_enabled'] is False
        response = client.post('/api/bots', json={'token': '900001:TEST_TENANT'})
        assert response.status_code == 503
        assert '反向代理' in response.json()['detail'] and 'PUBLIC_BASE_URL' in response.json()['detail']
        assert client.get('/api/bots').json() == []


def test_webhook_registration_waits_for_https_on_restart(deployment, monkeypatch):
    urls = []
    monkeypatch.setattr(TeleBot, 'get_me', lambda self: SimpleNamespace(
        id=900001, username='test_bot', first_name='Test'))
    monkeypatch.setattr(TeleBot, 'set_webhook', lambda self, **kw: urls.append(kw['url']) or True)
    with TestClient(create_app()) as client:
        password = (deployment / 'initial-admin-password').read_text().strip()
        login = client.post('/api/auth/login', json={'username': 'admin', 'password': password})
        headers = {'Authorization': 'Bearer ' + login.json()['access_token']}
        bot = client.post('/api/bots', headers=headers, json={'token': '900001:TEST_TENANT'}).json()
        webhook = '/webhook/' + bot['bot_uid']
        assert urls == ['https://panel.example.org' + webhook]
    monkeypatch.delenv('PUBLIC_BASE_URL')
    with TestClient(create_app()) as client:
        existing = client.get('/api/bots/1', headers=headers).json()
        assert existing['status'] == 'error' and 'PUBLIC_BASE_URL' in existing['status_message']
        assert len(urls) == 1
    monkeypatch.setenv('PUBLIC_BASE_URL', 'https://proxy.example.org/')
    with TestClient(create_app()) as client:
        assert client.get('/api/auth/public-config').json()['telegram_https_configured'] is True
        assert client.get('/api/bots/1', headers=headers).json()['status'] == 'pending_group'
        assert urls == ['https://panel.example.org' + webhook, 'https://proxy.example.org' + webhook]


def test_first_boot_and_recreation_preserve_login_and_encrypted_tokens(deployment, caplog):
    with TestClient(create_app()) as client:
        password = (deployment / 'initial-admin-password').read_text().strip()
        assert len(password) >= 20
        if os.name != 'nt':
            assert all(path.stat().st_mode & 0o077 == 0 for path in deployment.iterdir())
        creds = {'username': 'admin', 'password': password}
        access = client.post('/api/auth/login', json=creds).raise_for_status().json()['access_token']
        payload = encrypt_bot_token('123456:TEST_ONLY')
    files = {p.name: p.read_bytes() for p in deployment.iterdir()}
    assert files['master.key'] != files['jwt.key']
    assert all(value.decode().strip() not in caplog.text for value in files.values())
    (deployment / 'initial-admin-password').unlink()
    with TestClient(create_app()) as client:
        assert decrypt_bot_token(payload) == '123456:TEST_ONLY'
        assert client.get('/api/auth/me', headers={'Authorization': 'Bearer ' + access}).status_code == 200
        assert client.post('/api/auth/login', json=creds).status_code == 200
        assert not (deployment / 'initial-admin-password').exists()


def test_existing_database_requires_its_original_keys(deployment, monkeypatch):
    monkeypatch.setenv('ADMIN_INIT_PASSWORD', secrets.token_urlsafe(24))
    with TestClient(create_app()):
        assert not (deployment / 'initial-admin-password').exists()
    (deployment / 'master.key').unlink()
    with pytest.raises(RuntimeError, match='master.key'), TestClient(create_app()):
        pass
    assert not (deployment / 'master.key').exists()


def test_existing_keys_are_never_overwritten(deployment, monkeypatch):
    original = secrets.token_hex(32)
    monkeypatch.setenv('MASTER_ENCRYPTION_KEY', original)
    with TestClient(create_app()):
        assert (deployment / 'master.key').read_text().strip() == original
    monkeypatch.setenv('MASTER_ENCRYPTION_KEY', secrets.token_hex(32))
    with pytest.raises(RuntimeError, match='master.key'), TestClient(create_app()):
        pass
    assert (deployment / 'master.key').read_text().strip() == original

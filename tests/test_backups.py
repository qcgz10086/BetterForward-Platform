"""Exercise encrypted snapshots and restore into separate, empty installations."""

import asyncio
from contextlib import closing
import io
import json
import os
import sqlite3
from types import SimpleNamespace
import zipfile

from fastapi.testclient import TestClient
import pytest
from telebot import TeleBot

from platform_app.main import create_app
from tests.test_platform_auth import client, _admin_token
from tests.test_platform_bots_api import api, create_bot


PASSWORD = 'only-for-tests-迁移'
TOKEN = '900001:TEST_TENANT_TOKEN'


def export(api, path='/api/bots/1/backup'):
    response = api.post(path, json={'password': PASSWORD})
    assert response.status_code == 200, response.text[:120] if response.status_code != 200 else ''
    assert response.headers['content-type'] == 'application/octet-stream'
    assert 'attachment' in response.headers['content-disposition'] and '.bfb' in response.headers['content-disposition']
    assert 'no-store' in response.headers['cache-control']
    blob = response.content
    for sensitive in [b'SQLite format 3', b'private-greeting', b'test-sensitive-key', TOKEN.encode(),
                      os.environ['MASTER_ENCRYPTION_KEY'].encode()]:
        assert sensitive not in blob
    return blob


def restore(api, blob, password=PASSWORD, token=TOKEN, owner_id=1, tg_api_url='', **kwargs):
    return api.post('/api/admin/restore-bot', data={'password': password, 'token': token, 'owner_id': owner_id,
                                                   'tg_api_url': tg_api_url},
                    files={'backup': ('transfer.bfb', blob, 'application/octet-stream')}, **kwargs)


def seed(api):
    bot = api.post('/api/bots', json={'token': TOKEN, 'group_id': -100001, 'language': 'ja_JP'}).raise_for_status().json()
    api.put('/api/bots/1/general', json={'time_zone': 'Asia/Tokyo', 'tguard_api_url': 'https://tguard.example',
                                        'tguard_api_key': 'test-sensitive-key'}).raise_for_status()
    api.put('/api/bots/1/captcha', json={'methods': ['qa', 'tguard'], 'captcha_verification_days': 7,
                                        'qa': [{'question': 'test?', 'answers': ['Hi', 'Hello']}]}).raise_for_status()
    api.post('/api/bots/1/spam-keywords', json={'keywords': ['迁移', 'keyword,one']}).raise_for_status()
    return bot


def test_online_bot_backup_restores_committed_wal_and_history(api, monkeypatch, tmp_path):
    bot = seed(api)
    api.put('/api/bots/1/ai', json={'revision': 0, 'config': {'translation': True},
                                   'api_key': 'test-key-not-exported'}).raise_for_status()
    live = api.app.state.manager.instances[1]
    with closing(live.database.get_connection()) as c:
        c.execute('PRAGMA wal_autocheckpoint=0')
        c.execute('INSERT INTO topics(user_id,thread_id,note) VALUES (123,456,?)', ('visitor',))
        c.execute('INSERT INTO messages(received_id,forwarded_id,topic_id,in_group) VALUES(12,13,456,0)')
        c.execute('UPDATE settings SET value=? WHERE key=?', ('private-greeting', 'default_message'))
        c.execute('BEGIN')
        c.execute('INSERT INTO topics(user_id,thread_id) VALUES (222,777)')
        archive = export(api)
        c.rollback()
    assert api.app.state.manager.instances[bot['id']] is live
    assert restore(api, archive).status_code == 409
    assert not list(api.app.state.manager.settings.data_dir.glob('backup-*'))
    monkeypatch.setenv('DATA_DIR', str(tmp_path / 'other'))
    monkeypatch.setenv('MASTER_ENCRYPTION_KEY', '22' * 32)
    with TestClient(create_app()) as target:
        target.headers['Authorization'] = 'Bearer ' + _admin_token(target)
        assert restore(target, archive, token='900002:TEST_ANOTHER_BOT').status_code == 422
        assert target.get('/api/bots').json() == []
        restored = restore(target, archive)
        assert restored.status_code == 201, restored.text
        row = restored.json()
        assert row['language'] == 'ja_JP' and row['group_id'] == bot['group_id'] and row['status'] == 'running'
        assert row['bot_uid'] != bot['bot_uid']
        ai = target.get('/api/bots/1/ai').raise_for_status().json()
        assert ai['revision'] == 0 and not ai['has_key'] and not ai['config']['translation']
        config = target.get('/api/bots/1/general').json()
        assert config['default_message'] == 'private-greeting' and config['tguard_api_key'] == 'test-sensitive-key'
        assert target.get('/api/bots/1/captcha').json()['qa'][0]['answers'] == ['Hi', 'Hello']
        assert target.get('/api/bots/1/spam-keywords').json() == ['迁移', 'keyword,one']
        with closing(target.app.state.manager.instances[1].database.get_connection()) as db:
            assert db.execute('SELECT thread_id,note FROM topics').fetchall() == [(456, 'visitor')]
            assert db.execute('SELECT received_id,forwarded_id,topic_id FROM messages').fetchall() == [(12,13,456)]


def test_bad_backup_rejected_before_registration(api, monkeypatch):
    create_bot(api)
    blob = export(api)
    platform = export(api, '/api/admin/backup')
    monkeypatch.setattr(TeleBot, 'get_me', lambda *a: pytest.fail('Incomplete backup reached Telegram'))
    assert restore(api, blob, tg_api_url='https://').status_code == 422
    for bad, password in [(blob, 'incorrect-passphrase'), (blob[:-1], PASSWORD), (b'bad', PASSWORD),
                          (blob[:62] + b'changed' + blob[69:], PASSWORD), (platform, PASSWORD)]:
        assert restore(api, bad, password).status_code == 422
    assert len(api.get('/api/bots').json()) == 1
    root = api.app.state.manager.settings.data_dir
    assert not list(root.glob('backup-*')) and not list(root.glob('legacy-*'))


def test_backup_permissions_and_invalid_source(api):
    create_bot(api)
    password = os.urandom(12).hex()
    api.post('/api/admin/users', json={'username': 'someone', 'password': password,
                                       'display_name': 'Alice'}).raise_for_status()
    login = api.post('/api/auth/login', json={'username': 'someone', 'password': password}).json()
    headers = {'Authorization': 'Bearer ' + login['access_token']}
    assert api.post('/api/bots/1/backup', headers=headers, json={'password': PASSWORD}).status_code == 404
    assert api.post('/api/admin/backup', headers=headers, json={'password': PASSWORD}).status_code == 403
    assert restore(api, b'bad', headers=headers).status_code == 403
    assert api.post('/api/bots/1/backup', json={'password': 'short'}).status_code == 422
    assert api.post('/api/bots/1/backup', json={'password': ' ' * 10}).status_code == 422
    bot = api.post('/api/bots', json={'token': '900002:OTHER_BOT'}, headers=headers).json()
    assert api.post(f"/api/bots/{bot['id']}/backup", headers=headers, json={'password': PASSWORD}).status_code == 200
    manager = api.app.state.manager
    (manager.tenant_dir(1) / 'spam_keywords.json').write_text('not-json', encoding='utf-8')
    assert api.post('/api/bots/1/backup', json={'password': PASSWORD}).status_code == 503
    assert api.post('/api/admin/backup', json={'password': PASSWORD}).status_code == 503
    assert not list(manager.settings.data_dir.glob('backup-*'))


def test_paused_bot_cannot_export_missing_keyword_file_as_an_empty_list(api):
    seed(api)
    api.post('/api/bots/1/toggle', json={'enabled': False}).raise_for_status()
    keywords = api.app.state.manager.tenant_dir(1) / 'spam_keywords.json'
    keywords.rename(keywords.with_suffix('.saved'))
    for endpoint in ('/api/bots/1/backup', '/api/admin/backup'):
        failed = api.post(endpoint, json={'password': PASSWORD})
        assert failed.status_code == 503 and '垃圾词' in failed.json()['detail']
    assert not keywords.exists()


def test_view_or_restart_cannot_replace_a_lost_keyword_list(api):
    seed(api)
    api.post('/api/bots/1/toggle', json={'enabled': False}).raise_for_status()
    words = api.app.state.manager.tenant_dir(1) / 'spam_keywords.json'
    saved = words.rename(words.with_suffix('.saved'))
    assert api.get('/api/bots/1/spam-keywords').status_code == 503
    status = api.post('/api/bots/1/toggle', json={'enabled': True}).raise_for_status().json()
    assert status['status'] == 'error' and '垃圾词' in status['status_message']
    assert not words.exists()
    assert api.post('/api/admin/backup', json={'password': PASSWORD}).status_code == 503
    saved.rename(words)
    assert api.post('/api/bots/1/toggle', json={'enabled': True}).json()['status'] == 'running'
    assert api.get('/api/bots/1/spam-keywords').json() == ['迁移', 'keyword,one']


def test_older_site_archive_with_utf16_keywords_restores_readable_file(api, tmp_path):
    from platform_app import backup

    seed(api)
    packed, source, dest = tmp_path / 'legacy.zip', tmp_path / 'legacy.bfb', tmp_path / 'restored'
    with io.BytesIO(export(api, '/api/admin/backup')) as src, zipfile.ZipFile(packed, 'x') as out:
        with backup._verified_archive(src, tmp_path, PASSWORD, 'platform') as (archive, _):
            for name in archive.namelist():
                data = archive.read(name)
                if name.endswith('spam_keywords.json'):
                    data = data.decode().encode('utf-16')
                out.writestr(name, data)
    backup._encrypt(packed, source, PASSWORD)
    backup.restore_platform(source, dest, PASSWORD)
    path = dest / 'tenants/bot_1/spam_keywords.json'
    assert json.loads(path.read_text(encoding='utf-8'))['keywords'] == ['迁移', 'keyword,one']


def test_old_pending_bot_can_bind_once_without_a_keyword_file(api):
    create_bot(api, group=False)
    manager = api.app.state.manager
    words = manager.tenant_dir(1) / 'spam_keywords.json'
    # Emulate an unbound tenant created before the first-start marker existed.
    with closing(sqlite3.connect(manager.storage_path(1))) as conn, conn:
        conn.execute("DELETE FROM settings WHERE key='platform_group_id'")
    words.unlink()
    assert api.put('/api/bots/1', json={'group_id': -100001}).json()['status'] == 'running'
    assert api.get('/api/bots/1/spam-keywords').json() == []
    api.put('/api/bots/1', json={'group_id': None}).raise_for_status()
    words.unlink()
    assert api.get('/api/bots/1/spam-keywords').status_code == 503
    assert not words.exists()


def test_unreadable_keyword_file_prevents_takeover_and_export(api, monkeypatch):
    create_bot(api)
    api.post('/api/bots/1/toggle', json={'enabled': False}).raise_for_status()
    words = api.app.state.manager.tenant_dir(1) / 'spam_keywords.json'
    words.write_text('{"keywords":["kept"]}', encoding='utf-16')
    monkeypatch.setattr(TeleBot, 'set_webhook', lambda *a, **kw: pytest.fail('unexpected registration'))
    assert api.post('/api/admin/backup', json={'password': PASSWORD}).status_code == 503
    status = api.post('/api/bots/1/toggle', json={'enabled': True}).json()
    assert status['status'] == 'error' and '垃圾词' in status['status_message']
    assert 'kept' in words.read_text(encoding='utf-16')


@pytest.mark.parametrize('change', ['pause', 'rotate', 'add', 'ai_clear'])
def test_platform_rejects_catalog_change_during_export(api, monkeypatch, change):
    from platform_app import backup

    create_bot(api)
    if change == 'ai_clear':
        api.put('/api/bots/1/ai', json={'revision': 0, 'config': {'translation': True},
                                       'api_key': 'previous-test-key'}).raise_for_status()
    original = backup._bot_entry

    def while_exporting(*args):
        entry = original(*args)
        if change == 'pause':
            api.post('/api/bots/1/toggle', json={'enabled': False}).raise_for_status()
        elif change == 'rotate':
            api.put('/api/bots/1', json={'token': '900001:VALID_REPLACEMENT'}).raise_for_status()
        elif change == 'ai_clear':
            api.put('/api/bots/1/ai', json={'revision': 1, 'config': {}, 'clear_key': True}).raise_for_status()
        else:
            api.post('/api/bots', json={'token': '900002:OTHER_BOT'}).raise_for_status()
        return entry

    with monkeypatch.context() as patch:
        patch.setattr(backup, '_bot_entry', while_exporting)
        failed = api.post('/api/admin/backup', json={'password': PASSWORD})
    assert failed.status_code == 503 and '重试' in failed.json()['detail']
    assert not list(api.app.state.manager.settings.data_dir.glob('backup-*'))
    export(api, '/api/admin/backup')


def test_interrupted_download_only_stages_ciphertext_and_cleans_up(api):
    from platform_app.routers.backups import _export

    create_bot(api)
    manager = api.app.state.manager
    response = _export(manager, PASSWORD)
    files = [p.name for p in manager.settings.data_dir.glob('backup-*/*')]

    async def disconnect(event):
        if event['type'] == 'http.response.body':
            raise ConnectionError

    scope = {'type': 'http', 'method': 'POST', 'headers': [], 'asgi': {'spec_version': '2.4'}}
    with pytest.raises(ConnectionError):
        asyncio.run(response(scope, None, disconnect))
    assert not list(manager.settings.data_dir.glob('backup-*'))
    assert files == ['backup.bfb']


def test_paused_bot_migration_preserves_prior_groups_and_checks_telegram_identity(api, monkeypatch, tmp_path):
    seed(api)
    with closing(api.app.state.manager.instances[1].database.get_connection()) as conn:
        conn.execute('INSERT INTO topics(user_id, thread_id) VALUES(900, 654)')
    api.post('/api/bots/1/toggle', json={'enabled': False}).raise_for_status()
    api.put('/api/bots/1', json={'group_id': -100002}).raise_for_status()
    blob = export(api)
    monkeypatch.setenv('DATA_DIR', str(tmp_path / 'migrated'))
    with TestClient(create_app()) as target:
        target.headers['Authorization'] = 'Bearer ' + _admin_token(target)
        with monkeypatch.context() as m:
            m.setattr(TeleBot, 'get_me', lambda self: SimpleNamespace(id=900009))
            m.setattr(TeleBot, 'set_webhook', lambda *a, **kw: pytest.fail('Wrong bot took control'))
            rejected = restore(target, blob)
            assert rejected.status_code == 422 and '不一致' in rejected.json()['detail']
            assert target.get('/api/bots').json() == []
        assert restore(target, blob).json()['group_id'] == -100002
        assert target.get('/api/bots/1/stats').json()['users'] == 0
        target.put('/api/bots/1', json={'group_id': -100001}).raise_for_status()
        with closing(target.app.state.manager.instances[1].database.get_connection()) as conn:
            assert conn.execute('SELECT user_id, thread_id FROM topics').fetchall() == [(900, 654)]


def test_removing_old_bot_after_transfer_keeps_new_webhook(api, monkeypatch, tmp_path):
    bot = create_bot(api)
    api.post('/api/bots/1/toggle', json={'enabled': False}).raise_for_status()
    blob = export(api)
    with monkeypatch.context() as target_env:
        target_env.setenv('DATA_DIR', str(tmp_path / 'new-platform'))
        target_env.setenv('PUBLIC_BASE_URL', 'https://new.example')
        with TestClient(create_app()) as target:
            target.headers['Authorization'] = 'Bearer ' + _admin_token(target)
            moved = restore(target, blob).raise_for_status().json()
            assert moved['status'] == 'running' and moved['bot_uid'] != bot['bot_uid']
    manager = api.app.state.manager
    with manager.client(manager.row(1)) as telegram:
        new_url = 'https://new.example/webhook/' + moved['bot_uid']
        assert telegram.get_webhook_info().url == new_url
        assert api.delete('/api/bots/1').status_code == 204
        assert api.get('/api/bots/1').status_code == 404
        assert telegram.get_webhook_info().url == new_url


def test_failed_webhook_lookup_keeps_tenant_and_registration(api, monkeypatch):
    create_bot(api)
    def unreachable(self):
        raise TimeoutError

    monkeypatch.setattr(TeleBot, 'get_webhook_info', unreachable)
    response = api.delete('/api/bots/1')
    assert response.status_code == 502
    assert api.get('/api/bots/1').json()['status'] == 'running'
    assert api.app.state.manager.storage_path(1).is_file()


def test_platform_does_not_export_unreadable_bot_tokens(api, monkeypatch):
    create_bot(api)
    monkeypatch.setenv('MASTER_ENCRYPTION_KEY', '22' * 32)
    failed = api.post('/api/admin/backup', json={'password': PASSWORD})
    assert failed.status_code == 503 and 'MASTER_ENCRYPTION_KEY' in failed.json()['detail']
    assert not list(api.app.state.manager.settings.data_dir.glob('backup-*'))


def test_whole_platform_restores_into_new_directory_only(api, monkeypatch, tmp_path):
    from platform_app.backup import restore_platform, BackupError

    seed(api)
    api.put('/api/bots/1/ai', json={'revision': 0, 'config': {'moderation': True, 'threshold': 73},
                                   'api_key': 'test-ai-backup-key'}).raise_for_status()
    api.post('/api/bots', json={'token': '900002:OTHER_BOT'}).raise_for_status()
    api.post('/api/bots/2/toggle', json={'enabled': False}).raise_for_status()
    api.post('/api/admin/invites', json={'max_uses': 3}).raise_for_status()
    blob = export(api, '/api/admin/backup')
    dest = tmp_path / 'restored'
    source = tmp_path / 'platform.bfb'
    source.write_bytes(blob)
    with pytest.raises(BackupError):
        restore_platform(source, dest, 'wrong-password')
    assert not dest.exists()
    with monkeypatch.context() as patch:
        patch.setenv('MASTER_ENCRYPTION_KEY', '22' * 32)
        with pytest.raises(BackupError):
            restore_platform(source, dest, PASSWORD)
    assert not dest.exists()
    from platform_app import backup
    unpack = backup._unpack_db

    def disk_full(archive, name, target, limit):
        if name == 'tenants/bot_2/storage.db':
            raise OSError('disk full')
        unpack(archive, name, target, limit)

    with monkeypatch.context() as patch:
        patch.setattr(backup, '_unpack_db', disk_full)
        with pytest.raises(OSError, match='disk full'):
            restore_platform(source, dest, PASSWORD)
    assert not dest.exists() and not list(tmp_path.glob('.bf-restore-*'))
    restore_platform(source, dest, PASSWORD)
    with pytest.raises(BackupError):
        restore_platform(source, dest, PASSWORD)
    assert not list(dest.rglob('cache')) and not list(dest.rglob('.env'))
    monkeypatch.setenv('DATA_DIR', str(dest))
    with TestClient(create_app()) as target:
        target.headers['Authorization'] = 'Bearer ' + _admin_token(target)
        assert target.get('/api/admin/invites').json()[0]['max_uses'] == 3
        rows = {b['id']: b['status'] for b in target.get('/api/bots').json()}
        assert rows == {1: 'running', 2: 'stopped'}
        assert target.get('/api/bots/1/spam-keywords').json() == ['迁移', 'keyword,one']
        assert target.get('/api/bots/1/captcha').json()['captcha_verification_days'] == 7
        runtime = target.app.state.manager.instances[1].message_handler.ai
        assert runtime.key == 'test-ai-backup-key' and runtime.config.threshold == 73
        assert 'test-ai-backup-key' not in target.get('/api/bots/1/ai').text

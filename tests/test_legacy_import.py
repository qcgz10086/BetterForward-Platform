"""Legacy imports retain topic IDs and settings through tenant migrations."""

import importlib
from contextlib import closing
import sqlite3
import time
import pytest
from tests.test_platform_bots_api import api, create_bot
from tests.test_platform_auth import client
from platform_app.master_bot import MasterBot


def test_master_links_are_published_only_for_the_active_webhook(api, monkeypatch,
                                                               start_master=MasterBot.start):
    master = api.app.state.master
    menus = []
    monkeypatch.setattr(master.bot, "set_chat_menu_button",
                        lambda **kw: menus.append(kw["menu_button"].web_app.url) or True)
    start_master(master)
    invite = api.post("/api/admin/invites", json={"count": 1}).json()[0]
    assert invite["invite_url"].startswith("https://t.me/forward_test_bot?start=inv_")
    assert menus == [master.settings.public_base_url]
    monkeypatch.setattr(master.bot, "set_webhook", lambda **kw: False)
    start_master(master)
    assert api.get("/api/admin/invites").json()[0]["invite_url"] is None
    assert api.get("/api/auth/public-config").json()["master_bot_username"] is None
    assert len(menus) == 1


def test_import_old_snapshot_preserves_topics_and_settings(api, tmp_path):
    path = tmp_path / "legacy.db"
    importlib.import_module("db_migrate.20240501_init").upgrade(str(path))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("INSERT INTO topics(user_id,thread_id) VALUES(456,789)")
        conn.execute("INSERT INTO settings(key,value) VALUES('legacy_custom','preserved')")
    response = api.post("/api/admin/import-legacy", data={"owner_id": 1,
        "token": "900002:TEST_IMPORTED_TOKEN", "group_id": -100002, "language": "en_US"},
        files={"database": ("storage.db", path.read_bytes(), "application/octet-stream"),
               "keywords": ("spam_keywords.json", b'{"keywords":["old-keyword"]}', "application/json")})
    assert response.status_code == 201, response.text
    bot_id = response.json()["id"]
    instance = api.app.state.manager.instances[bot_id]
    with closing(instance.database.get_connection()) as conn:
        assert conn.execute("SELECT thread_id FROM topics WHERE user_id=456").fetchone()[0] == 789
        assert instance.database.get_setting("legacy_custom") == "preserved"
        assert instance.database.get_setting("db_version") == "20261021"
        assert instance.keyword_detector.get_all_keywords() == ["old-keyword"]

    fresh = api.app.state.manager.instances[create_bot(api)["id"]]
    assert fresh.database.get_setting("legacy_custom") is None
    assert fresh.keyword_detector.get_all_keywords() == []
    with closing(fresh.database.get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM topics").fetchone() == (0,)


def test_invalid_import_creates_no_bot(api):
    response = api.post("/api/admin/import-legacy", data={"owner_id": 1,
        "token": "900002:TEST_IMPORTED_TOKEN", "group_id": -100002},
        files={"database": ("bad.db", b"not sqlite", "application/octet-stream")})
    assert response.status_code == 422
    assert api.get("/api/bots").json() == []


@pytest.mark.parametrize("version", ["20261021", None, "not-a-version"])
def test_incomplete_legacy_database_never_reaches_the_bot_list(api, tmp_path, version):
    path = tmp_path / "incomplete.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE settings(key TEXT, value TEXT)")
        conn.execute("INSERT INTO settings VALUES('db_version',?)", (version,))
        conn.execute("CREATE TABLE topics(user_id INTEGER, thread_id INTEGER)")
        conn.execute("CREATE TABLE auto_response(key TEXT, value TEXT)")
    result = api.post("/api/admin/import-legacy", data={"owner_id": 1,
        "token": "900002:TEST_IMPORTED_TOKEN", "group_id": -100002},
        files={"database": ("incomplete.db", path.read_bytes(), "application/octet-stream")})
    assert result.status_code == 422
    assert api.get("/api/bots").json() == []
    assert not list((tmp_path / "data").glob("legacy-*"))


def test_master_start_invite_link_and_secret(api, monkeypatch):
    from telebot import TeleBot

    entries = []
    monkeypatch.setattr(TeleBot, "send_message", lambda self, chat_id, text, **kwargs: entries.append(kwargs))
    master = api.app.state.master
    assert api.post("/webhook/master", json={"update_id": 1}).status_code == 403
    response = api.post("/webhook/master", headers={"X-Telegram-Bot-Api-Secret-Token": master.secret},
        json={"update_id": 1, "message": {"message_id": 1, "date": 1,
              "chat": {"id": 123, "type": "private"}, "text": "/start inv_INV-TEST1234"}})
    assert response.status_code == 200
    for _ in range(100):
        if entries:
            break
        time.sleep(0.01)
    assert "invite=INV-TEST1234" in entries[0]["reply_markup"].keyboard[0][0].web_app.url

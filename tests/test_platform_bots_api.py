"""Hosted API integration with real tenant stores and mocked Telegram transport."""

import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest
from telebot import TeleBot

from tests.test_platform_auth import client, _admin_token
from platform_app.db import connection
from platform_app.security import decrypt_bot_token


@pytest.fixture
def api(client, monkeypatch):
    monkeypatch.setattr(TeleBot, "get_me", lambda self: SimpleNamespace(
        id=int(self.token.split(":")[0]), username="forward_test_bot", first_name="Forward Test"))
    webhooks = {}

    def register(bot, *, url, **kwargs):
        webhooks[bot.token] = url
        return True

    def unregister(bot, **kwargs):
        webhooks.pop(bot.token, None)
        return True

    monkeypatch.setattr(TeleBot, "set_webhook", register)
    monkeypatch.setattr(TeleBot, "get_webhook_info", lambda self: SimpleNamespace(url=webhooks.get(self.token, '')))
    monkeypatch.setattr(TeleBot, "delete_webhook", unregister)
    monkeypatch.setattr(TeleBot, "get_chat", lambda self, chat_id: SimpleNamespace(
        id=chat_id, title="Forward group", is_forum=True))
    monkeypatch.setattr(TeleBot, "get_chat_member", lambda *args: SimpleNamespace(
        status="administrator", can_manage_topics=True, can_delete_messages=True))
    monkeypatch.setattr(TeleBot, "set_message_reaction", lambda *args, **kwargs: True)
    monkeypatch.setattr(TeleBot, "set_my_commands", lambda *args, **kwargs: True)
    monkeypatch.setattr(TeleBot, "create_forum_topic", lambda *args, **kwargs: SimpleNamespace(message_thread_id=99))
    monkeypatch.setattr("telebot.apihelper.create_forum_topic", lambda *args, **kwargs: {"message_thread_id": 99})
    monkeypatch.setattr(TeleBot, "pin_chat_message", lambda *args, **kwargs: True)
    monkeypatch.setattr(TeleBot, "send_message", lambda *args, **kwargs: SimpleNamespace(message_id=1))
    client.headers["Authorization"] = f"Bearer {_admin_token(client)}"
    return client


def create_bot(api, group=True):
    response = api.post("/api/bots", json={"token": "900001:TEST_TENANT_TOKEN",
                        **({"group_id": -100001} if group else {})})
    assert response.status_code == 201, response.text
    return response.json()


def test_token_encryption_settings_cache_sync_and_disabled_owner(api):
    created = create_bot(api)
    assert created["status"] == "running", created
    assert "encrypted_token" not in created
    assert "webhook_secret" not in created
    assert "TEST_TENANT_TOKEN" not in str(created)
    with connection() as conn:
        stored = conn.execute("SELECT * FROM tenant_bots WHERE id=?", (created["id"],)).fetchone()
    assert decrypt_bot_token(stored["encrypted_token"]) == "900001:TEST_TENANT_TOKEN"
    assert "TEST_TENANT_TOKEN" not in stored["encrypted_token"]
    instance = api.app.state.manager.instances[created["id"]]
    response = api.put(f"/api/bots/{created['id']}/general", json={
        "default_message": "Hello from the panel", "time_zone": "Asia/Shanghai"})
    assert response.status_code == 200, response.text
    assert instance.database.get_setting("default_message") == "Hello from the panel"
    assert instance.cache.get("setting_default_message") == "Hello from the panel"
    assert str(instance.time_zone) == "Asia/Shanghai"
    assert api.put(f"/api/bots/{created['id']}/general", json={"db_version": "0"}).status_code == 422

    stopped = api.post(f"/api/bots/{created['id']}/toggle", json={"enabled": False})
    assert stopped.json()["status"] == "stopped"
    assert created["id"] not in api.app.state.manager.instances
    restarted = api.post(f"/api/bots/{created['id']}/toggle", json={"enabled": True})
    assert restarted.json()["status"] == "running"


def test_ownership_and_webhook_secret_and_group_discovery(api):
    created = create_bot(api, False)
    assert created["status"] == "pending_group"
    uid, bot_id = created["bot_uid"], created["id"]
    assert api.post(f"/webhook/{uid}", json={"update_id": 1}).status_code == 403
    with connection() as conn:
        secret = conn.execute("SELECT webhook_secret FROM tenant_bots WHERE id=?", (bot_id,)).fetchone()[0]
    response = api.post(f"/webhook/{uid}", headers={"X-Telegram-Bot-Api-Secret-Token": secret}, json={
        "update_id": 1,
        "my_chat_member": {"chat": {"id": -100009, "type": "supergroup", "title": "Auto Group", "is_forum": True},
            "from": {"id": 123, "is_bot": False, "first_name": "Admin"}, "date": 1,
            "old_chat_member": {"status": "member", "user": {"id": 900001, "is_bot": True, "first_name": "Bot"}},
            "new_chat_member": {"status": "administrator", "user": {"id": 900001, "is_bot": True, "first_name": "Bot"},
                "can_manage_topics": True, "can_delete_messages": True,
                **{key: True for key in ("can_be_edited", "is_anonymous", "can_manage_chat",
                    "can_manage_video_chats", "can_restrict_members", "can_promote_members",
                    "can_change_info", "can_invite_users", "can_post_stories", "can_edit_stories", "can_delete_stories")}}}})
    assert response.status_code == 200, response.text
    for _ in range(100):
        candidates = api.get(f"/api/bots/{bot_id}/candidate-groups").json()
        if candidates:
            break
        time.sleep(0.01)
    assert candidates[0]["chat_id"] == -100009
    assert api.put(f"/api/bots/{bot_id}", json={"group_id": -100009}).json()["status"] == "running"
    user = api.post("/api/admin/users", json={"username": "other", "password": "other-user-pass", "display_name": "Other"}).json()
    login = api.post("/api/auth/login", json={"username": "other", "password": "other-user-pass"}).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    assert api.get(f"/api/bots/{bot_id}/general", headers=headers).status_code == 404
    assert api.delete(f"/api/bots/{bot_id}", headers=headers).status_code == 404
    assert api.get("/api/admin/users", headers=headers).status_code == 403


def test_all_configuration_and_visitor_workflows(api):
    created = create_bot(api)
    bot_id = created["id"]
    base = f"/api/bots/{bot_id}"
    assert api.put(base + "/captcha", json={"methods": ["math", "button"], "captcha_verification_days": 7}).status_code == 200
    assert api.get(base + "/captcha").json()["methods"] == ["math", "button"]
    assert api.put(base + "/permissions", json={"defaults": {"photo": "disable"}}).status_code == 200
    assert api.get(base + "/permissions").json()["defaults"]["photo"] == "disable"
    assert api.post(base + "/auto-responses", json={"key": "[", "is_regex": True, "value": "invalid"}).status_code == 422
    rule = api.post(base + "/auto-responses", json={"key": "hello", "value": "world"}).json()
    assert api.put(base + f"/auto-responses/{rule['id']}", json={"key": "hello", "value": "new"}).status_code == 200
    assert api.get(base + "/auto-responses").json()[0]["value"] == "new"
    template = api.post(base + "/templates", json={"content": "Thanks"}).json()
    assert api.get(base + "/templates").json()[0]["content"] == "Thanks"
    assert api.post(base + "/spam-keywords", json={"keywords": "spam\nscam"}).json() == ["spam", "scam"]
    assert api.request("DELETE", base + "/spam-keywords", json={"keywords": ["spam"]}).json() == ["scam"]
    instance = api.app.state.manager.instances[bot_id]
    conn = instance.database.get_connection()
    try:
        conn.execute("INSERT INTO topics(user_id,thread_id,note) VALUES(123,456,'Visitor')")
        conn.execute("INSERT INTO user_tags(user_id,tag) VALUES(123,'campaign')")
    finally:
        conn.close()
    assert api.post(base + "/visitors/123/ban").status_code == 200
    assert api.post(base + "/visitors/123/verify", json={"verified": True}).status_code == 200
    assert api.put(base + "/visitors/123/note", json={"note": "VIP"}).status_code == 200
    rows = api.get(base + "/visitors", params={"q": "#campaign", "banned": True, "verified": True}).json()
    assert rows["total"] == 1 and rows["items"][0]["note"] == "VIP"
    assert api.put(base + "/visitors/123/permissions", json={"photo": "allow"}).status_code == 200
    assert api.get(base + "/visitors/123/permissions").json()["photo"] == "allow"
    job = api.post(base + "/broadcast", json={"text": "Hello"}).json()
    for _ in range(100):
        progress = api.get(base + f"/broadcast/{job['task_id']}").json()
        if progress["status"] == "completed":
            break
        time.sleep(0.01)
    assert progress["total"] == 0
    assert len(api.get(base + "/stats").json()["daily"]) == 14
    assert api.delete(base + f"/templates/{template['id']}").status_code == 204
    assert api.delete(base + f"/auto-responses/{rule['id']}").status_code == 204


def test_dispatcher_preserves_actor_order_and_survives_handler_errors():
    import threading
    from platform_app.dispatcher import MultiBotDispatcher

    seen = []
    done = threading.Event()

    def handle(bot_id, update):
        if update.update_id == -1:
            raise RuntimeError("isolated test error")
        seen.append(update.update_id)
        if len(seen) == 40:
            done.set()

    dispatcher = MultiBotDispatcher(handle, num_workers=4)
    try:
        for i in [-1, *range(40)]:
            dispatcher.enqueue(1, SimpleNamespace(update_id=i, message=SimpleNamespace(
                chat=SimpleNamespace(type="private", id=123))))
        assert done.wait(5)
        assert seen == list(range(40))
    finally:
        dispatcher.stop()


def test_switch_group_restores_only_its_own_topics_and_messages(api, monkeypatch):
    bot = create_bot(api)
    bot_id = bot["id"]
    path = f"/api/bots/{bot_id}"
    manager = api.app.state.manager
    first = manager.instances[bot_id]
    first.cache.set("chat_123_threadid", 456)
    conn = first.database.get_connection()
    try:
        conn.execute("INSERT INTO topics(user_id,thread_id,note) VALUES(123,456,'first')")
        conn.execute("INSERT INTO messages(received_id,forwarded_id,topic_id,in_group) VALUES(1,2,456,0)")
    finally:
        conn.close()
    assert api.put(path, json={"group_id": 0}).status_code == 422
    unbound = api.put(path, json={"group_id": None, "language": None}).json()
    assert unbound["group_title"] is None and unbound["group_id"] is None
    assert unbound["status"] == "pending_group" and unbound["language"] == bot["language"]
    monkeypatch.setattr("telebot.apihelper.create_forum_topic", lambda **kw: {"message_thread_id": 100})
    assert api.put(path, json={"group_id": -100002}).json()["status"] == "running"
    second = manager.instances[bot_id]
    assert second.cache.get("chat_123_threadid") is None
    assert second.cache.get("spam_topic_id") is None
    conn = second.database.get_connection()
    try:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 0
        conn.execute("INSERT INTO topics(user_id,thread_id) VALUES(222,456)")
    finally:
        conn.close()
    assert api.put(path, json={"group_id": bot["group_id"]}).json()["status"] == "running"
    assert manager.instances[bot_id].cache.get("spam_topic_id") is None
    conn = manager.instances[bot_id].database.get_connection()
    try:
        assert conn.execute("SELECT user_id,thread_id,note FROM topics").fetchall() == [(123,456,"first")]
        assert conn.execute("SELECT topic_id FROM messages").fetchall() == [(456,)]
    finally:
        conn.close()


def test_check_reports_each_permission_and_preserves_pause(api, monkeypatch):
    bot = create_bot(api)
    path = f"/api/bots/{bot['id']}"
    monkeypatch.setattr(TeleBot, "get_webhook_info", lambda self: SimpleNamespace(
        url=f"https://platform.example/webhook/{bot['bot_uid']}"))
    member = SimpleNamespace(can_manage_topics=True, can_delete_messages=False)
    monkeypatch.setattr(TeleBot, "get_chat_member", lambda *args: member)
    result = api.post(path + "/check").json()
    assert result["status"] == "error"
    assert result["checks"]["is_forum"] and result["checks"]["can_manage_topics"]
    assert not result["checks"]["can_delete_messages"]
    member.can_delete_messages = True
    assert api.post(path + "/check").json()["status"] == "running"
    api.post(path + "/toggle", json={"enabled": False})
    assert api.post(path + "/check").json()["status"] == "stopped"


def test_invalid_captcha_and_failed_topic_reset_do_not_claim_success(api, monkeypatch):
    bot = create_bot(api)
    path = f"/api/bots/{bot['id']}"
    instance = api.app.state.manager.instances[bot["id"]]
    monkeypatch.setattr(instance, "reset_spam_topic", lambda: False)
    assert api.post(path + "/reset-spam-topic").status_code == 410
    original = api.get(path + "/captcha").json()
    for body in ({"methods": ["qa"]}, {"methods": ["sticker"], "sticker": {"mode": "match"}},
                 {"methods": ["tguard"]}, {"qa": [{"question": "x", "answers": 5}]}):
        assert api.put(path + "/captcha", json=body).status_code == 422
    assert api.get(path + "/captcha").json() == original
    body = {"methods": ["qa"], "qa": [{"question": "1+1", "answers": ["2"]}]}
    assert api.put(path + "/captcha", json=body).status_code == 200


def test_active_tguard_must_keep_a_valid_connection(api):
    bot = create_bot(api)
    path = f"/api/bots/{bot['id']}"
    engine = api.app.state.manager.instances[bot["id"]]
    original = {"tguard_api_url": "https://guard.example", "tguard_api_key": "local-test"}
    api.put(path + "/general", json=original).raise_for_status()
    api.put(path + "/captcha", json={"methods": ["tguard"]}).raise_for_status()
    for field, value in (("tguard_api_url", "https://"), ("tguard_api_url", None),
                         ("tguard_api_key", "  "), ("tguard_api_url", "invalid")):
        rejected = api.put(path + "/general", json={"default_message": "do not save", field: value})
        assert rejected.status_code == 422
        assert engine.database.get_setting("default_message") is None
        assert engine.database.get_setting(field) == engine.cache.get("setting_" + field) == original[field]
    api.put(path + "/captcha", json={"methods": ["button"]}).raise_for_status()
    api.put(path + "/general", json={"tguard_api_url": "", "tguard_api_key": ""}).raise_for_status()
    assert api.put(path + "/captcha", json={"methods": ["tguard"]}).status_code == 422


def test_invalid_sticker_mode_does_not_replace_match_with_any(api):
    bot = create_bot(api)
    path = f"/api/bots/{bot['id']}/captcha"
    original = {"methods": ["sticker"], "sticker": {"mode": "match", "file_id": "a", "file_unique_id": "b"}}
    api.put(path, json=original).raise_for_status()
    for sticker in ({"mode": "unknown"}, {"mode": "match", "file_id": "  ", "file_unique_id": "b"}):
        assert api.put(path, json={"methods": ["sticker"], "sticker": sticker}).status_code == 422
    assert api.get(path).json()["sticker"] == original["sticker"]


def test_paused_bot_can_save_tguard_after_group_change_clears_cache(api):
    bot = create_bot(api)
    base = f"/api/bots/{bot['id']}"
    api.put(base + "/general", json={"tguard_api_url": "https://guard.example",
                                     "tguard_api_key": "test-only"}).raise_for_status()
    api.post(base + "/toggle", json={"enabled": False}).raise_for_status()
    assert api.put(base, json={"group_id": -100003}).json()["status"] == "stopped"
    saved = api.put(base + "/captcha", json={"methods": ["tguard"]})
    assert saved.status_code == 200, saved.text
    assert api.post(base + "/toggle", json={"enabled": True}).json()["status"] == "running"
    engine = api.app.state.manager.instances[bot["id"]]
    assert engine.cache.get("setting_tguard_api_url") == "https://guard.example"
    assert api.get(base + "/captcha").json()["methods"] == ["tguard"]


def test_bad_keyword_file_cannot_be_silently_replaced(api):
    bot = create_bot(api)
    path = f"/api/bots/{bot['id']}/spam-keywords"
    file = api.app.state.manager.tenant_dir(bot["id"]) / "spam_keywords.json"
    for content in (b'{"keywords":["kept"', b'{"keywords":"invalid"}', b'{"keywords":[12]}'):
        file.write_bytes(content)
        result = api.post(path, json={"keywords": "new"})
        assert result.status_code == 503
        assert api.get(path).status_code == 503
        assert file.read_bytes() == content


def test_keyword_write_failure_keeps_existing_file_and_matching(api, monkeypatch):
    bot = create_bot(api)
    path = f"/api/bots/{bot['id']}/spam-keywords"
    detector = api.app.state.manager.instances[bot["id"]].keyword_detector
    detector.add_keyword("kept")
    file = Path(detector.keywords_file)
    before = file.read_bytes()

    def disk_full(data, handle, **kwargs):
        handle.write("{")
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(json, "dump", disk_full)
        response = api.post(path, json={"keywords": "two\nthree"})
    assert response.status_code == 503
    assert file.read_bytes() == before
    assert detector._check_message_text("KEPT") == "kept"
    assert not list(file.parent.glob("*.tmp"))


def test_keyword_batch_published_once_and_active_immediately(api, monkeypatch):
    bot = create_bot(api)
    path = f"/api/bots/{bot['id']}/spam-keywords"
    detector = api.app.state.manager.instances[bot["id"]].keyword_detector
    detector.add_keyword("old")
    assert detector._check_message_text("OLD") == "old"
    original = detector._save_keywords
    writes = []

    def save(data):
        writes.append(list(data["keywords"]))
        original(data)

    monkeypatch.setattr(detector, "_save_keywords", save)
    payload = {"keywords": "first\n  second  \nfirst\n  \nthird"}
    result = api.post(path, json=payload).raise_for_status().json()
    assert result == ["old", "first", "second", "third"]
    assert writes == [result]
    assert detector._check_message_text("SECOND") == "second"
    api.request("DELETE", path, json={"keywords": ["old", "second"]}).raise_for_status()
    assert writes[-1] == ["first", "third"] and len(writes) == 2
    assert detector._check_message_text("SECOND") is None


def test_keyword_batch_persists_while_paused_and_recovers_after_bad_external_edit(api):
    bot = create_bot(api)
    base = f"/api/bots/{bot['id']}"
    path = base + "/spam-keywords"
    api.post(base + "/toggle", json={"enabled": False}).raise_for_status()
    api.post(path, json={"keywords": ["中文", "a+b", "remove"]}).raise_for_status()
    api.request("DELETE", path, json={"keywords": ["remove"]}).raise_for_status()
    assert api.get(path).json() == ["中文", "a+b"]
    api.post(base + "/toggle", json={"enabled": True}).raise_for_status()
    detector = api.app.state.manager.instances[bot["id"]].keyword_detector
    assert detector._check_message_text("A+B") == "a+b"
    assert detector._check_message_text("aaab") is None
    file = Path(detector.keywords_file)
    file.write_bytes(b'{')
    assert api.request("DELETE", path, json={"keywords": ["中文"]}).status_code == 503
    assert file.read_bytes() == b'{' and detector._check_message_text("中文") == "中文"
    file.write_bytes(b'{"keywords":["repaired"]}')
    assert detector._check_message_text("REPAIRED") == "repaired"
    assert detector._check_message_text("A+B") is None

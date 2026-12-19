"""Exercise delivery across reloads, service restarts and changes of group."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gc
import sqlite3
from threading import Event, current_thread
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from telebot import TeleBot

from platform_app.bot_manager import BotManager
from platform_app.db import connection
from platform_app.dispatcher import MultiBotDispatcher
from platform_app.main import create_app
from platform_app.security import decrypt_bot_token
from src.config import current_language_var, get_current_language
from tests.helpers import make_api_error
from tests.test_platform_auth import client
from tests.test_platform_bots_api import api, create_bot


def webhook(api, bot, update):
    secret = api.app.state.manager.row(bot["id"])["webhook_secret"]
    return api.post(f"/webhook/{bot['bot_uid']}", json=update,
                    headers={"X-Telegram-Bot-Api-Secret-Token": secret})


def private_message(number, user_id=123):
    return {"update_id": number, "message": {
        "message_id": number, "date": 1, "text": str(number),
        "from": {"id": user_id, "first_name": "Visitor", "is_bot": False},
        "chat": {"id": user_id, "type": "private"}}}


def test_failed_restore_releases_both_services(api, monkeypatch):
    def fail(manager):
        raise RuntimeError("restore interrupted")

    monkeypatch.setattr(BotManager, "restore", fail)
    app = create_app()
    try:
        with pytest.raises(RuntimeError, match="restore interrupted"), TestClient(app):
            pytest.fail("Startup should have failed")
        assert all(not worker.is_alive() for worker in app.state.manager.dispatcher.workers)
        assert app.state.manager.broadcasts.stopping
        with pytest.raises(RuntimeError):
            app.state.master.pool.submit(lambda: None)
    finally:
        app.state.manager.shutdown()
        app.state.master.shutdown()


def test_shutdown_releases_tenant_files_without_waiting_for_automatic_gc(api):
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        bot = create_bot(api)
        manager = api.app.state.manager
        path = manager.storage_path(bot["id"])
        manager.shutdown()
        moved = path.rename(path.with_name("snapshot.db"))
        assert moved.is_file()
        moved.rename(path)
    finally:
        if was_enabled:
            gc.enable()
        gc.collect()


def test_connection_recovery_validates_identity_and_preserves_pause(api, monkeypatch):
    bot = create_bot(api)
    manager = api.app.state.manager
    path = f"/api/bots/{bot['id']}"
    instance = manager.instances[bot["id"]]
    original = manager.row(bot["id"])["encrypted_token"]
    result = api.put(path, json={"token": "900002:WRONG_BOT", "group_id": -100012})
    assert result.status_code == 422
    assert manager.instances[bot["id"]] is instance
    assert manager.row(bot["id"])["encrypted_token"] == original
    assert manager.row(bot["id"])["group_id"] == bot["group_id"]
    api.post(path + "/toggle", json={"enabled": False}).raise_for_status()
    replacement = "900001:VALID_REPLACEMENT"
    monkeypatch.setattr(TeleBot, "get_me", lambda self: SimpleNamespace(
        id=900001, username="renamed_bot", first_name="New name"))
    result = api.put(path, json={"token": replacement, "group_id": -100012, "language": "ja_JP"})
    assert result.status_code == 200 and replacement not in result.text
    saved = result.json()
    assert saved["status"] == "stopped" and saved["tg_bot_username"] == "renamed_bot"
    assert saved["tg_bot_name"] == "New name" and bot["id"] not in manager.instances
    assert decrypt_bot_token(manager.row(bot["id"])["encrypted_token"]) == replacement
    assert api.post(path + "/toggle", json={"enabled": True}).json()["status"] == "running"
    restored = manager.instances[bot["id"]]
    assert restored.bot.token == replacement and restored.group_id == -100012
    assert restored.language == "ja_JP"


def test_platform_bot_cannot_be_registered_as_a_tenant(api, monkeypatch):
    master = api.app.state.master
    registrations = []
    monkeypatch.setattr(TeleBot, "set_webhook", lambda *a, **kw: registrations.append(kw))
    result = api.post("/api/bots", json={"token": master.settings.master_bot_token})
    assert result.status_code == 409
    assert not registrations and not api.get("/api/bots").json()


def test_existing_tenant_promoted_to_master_keeps_its_webhook(api, monkeypatch):
    bot = create_bot(api)
    manager = api.app.state.manager
    base = f"/api/bots/{bot['id']}"
    calls = []
    monkeypatch.setattr(TeleBot, "set_webhook", lambda *a, **kw: calls.append("register"))
    monkeypatch.setattr(TeleBot, "delete_webhook", lambda *a: calls.append("remove"))
    assert api.put(base, json={"token": manager.settings.master_bot_token}).status_code == 409
    monkeypatch.setattr(manager, "master_id", str(bot["tg_bot_id"]))
    manager.reload_bot(bot["id"])
    assert manager.row(bot["id"])["status"] == "error" and bot["id"] not in manager.instances
    assert api.post(base + "/check").status_code == 409
    assert api.delete(base).status_code == 204
    assert not calls


@pytest.mark.parametrize("state", ["paused", "registration_failed", "unbound"])
def test_group_history_switches_even_without_a_running_instance(api, monkeypatch, state):
    bot = create_bot(api)
    base = f"/api/bots/{bot['id']}"
    manager = api.app.state.manager
    with closing(manager.instances[bot["id"]].database.get_connection()) as conn:
        conn.execute("INSERT INTO topics(user_id,thread_id,note) VALUES(123,456,'original')")
    if state == "paused":
        api.post(base + "/toggle", json={"enabled": False}).raise_for_status()
    if state == "registration_failed":
        monkeypatch.setattr(TeleBot, "set_webhook", lambda *a, **kw: False)
    changed = api.put(base, json={"group_id": None if state == "unbound" else -100002}).json()
    assert changed["status"] == {"paused": "stopped", "registration_failed": "error",
                                 "unbound": "pending_group"}[state]
    assert api.get(base + "/visitors").json()["total"] == 0
    monkeypatch.setattr(TeleBot, "set_webhook", lambda *a, **kw: True)
    restored = api.put(base, json={"group_id": bot["group_id"]}).json()
    assert restored["status"] == ("stopped" if state == "paused" else "running")
    assert api.get(base + "/visitors").json()["items"][0]["note"] == "original"


def test_invalid_webhook_bodies_are_rejected_before_dispatch(api, monkeypatch):
    bot = create_bot(api)
    master = api.app.state.master
    submitted = []
    monkeypatch.setattr(master, "submit", submitted.append)
    monkeypatch.setattr(api.app.state.manager.dispatcher, "enqueue", lambda *args: submitted.append(args))
    tenant_secret = api.app.state.manager.row(bot["id"])["webhook_secret"]
    for uid, secret in [(bot["bot_uid"], tenant_secret), ("master", master.secret)]:
        headers = {"X-Telegram-Bot-Api-Secret-Token": secret}
        for raw in (b"null", b"[]", b"{}", b'{"update_id":true}', b'{"update_id":"1"}'):
            assert api.post(f"/webhook/{uid}", headers=headers, content=raw).status_code == 400
        assert api.post(f"/webhook/{uid}", headers=headers, content=b" " * (2**21 + 1)).status_code == 413
    assert not submitted


def test_malformed_webhook_secrets_are_rejected(api):
    bot = create_bot(api)
    for uid in ("master", bot["bot_uid"]):
        response = api.post(f"/webhook/{uid}", json={"update_id": 1},
                            headers={b"X-Telegram-Bot-Api-Secret-Token": b"bad-\xc2\xa3"})
        assert response.status_code == 403


@pytest.mark.parametrize("state", ["stopped", "error"])
def test_inactive_bots_track_group_changes_without_forwarding(api, state, monkeypatch):
    bot = create_bot(api)
    base = f"/api/bots/{bot['id']}"
    manager = api.app.state.manager
    if state == "stopped":
        api.post(base + "/toggle", json={"enabled": False}).raise_for_status()
    else:
        manager.set_status(bot["id"], "error", "Webhook unavailable")
    dispatched = []
    monkeypatch.setattr(manager.dispatcher, "enqueue", lambda *args: dispatched.append(args))
    member = {"id": bot["tg_bot_id"], "is_bot": True, "first_name": "Test"}
    left = {"status": "left", "user": member}
    admin = {"status": "administrator", "user": member, **dict.fromkeys((
        "can_manage_topics", "can_delete_messages", "can_be_edited", "is_anonymous",
        "can_manage_chat", "can_manage_video_chats", "can_restrict_members", "can_promote_members",
        "can_change_info", "can_invite_users", "can_post_stories", "can_edit_stories", "can_delete_stories"), True)}
    change = {"chat": {"id": bot["group_id"], "type": "supergroup", "is_forum": True, "title": "Group"},
              "from": {"id": 123, "is_bot": False, "first_name": "Owner"}, "date": 1,
              "old_chat_member": left, "new_chat_member": admin}
    assert webhook(api, bot, {"update_id": 1, "my_chat_member": change}).status_code == 200
    assert api.get(base + "/candidate-groups").json()[0]["chat_id"] == bot["group_id"]
    change.update(old_chat_member=admin, new_chat_member=left)
    assert webhook(api, bot, {"update_id": 2, "my_chat_member": change}).status_code == 200
    assert api.get(base + "/candidate-groups").json() == []
    assert manager.row(bot["id"])["status"] == state
    assert webhook(api, bot, private_message(3)).status_code == (200 if state == "stopped" else 503)
    assert not dispatched


@pytest.mark.parametrize("operation", ["create_topic", "broadcast"])
def test_expired_token_notifies_owner_and_stops_further_delivery(api, monkeypatch, operation):
    bot = create_bot(api)
    base = f"/api/bots/{bot['id']}"
    manager = api.app.state.manager
    instance = manager.instances[bot["id"]]
    alerts, attempts = [], []
    manager.alert = lambda row, reason: alerts.append((row["id"], reason))

    def unauthorized(*args, **kwargs):
        attempts.append(True)
        raise make_api_error("Unauthorized", 401)

    if operation == "create_topic":
        monkeypatch.setattr("src.handlers.message_handler.create_forum_topic", unauthorized)
        assert webhook(api, bot, private_message(1)).status_code == 200
        with manager.dispatcher.condition:
            assert manager.dispatcher.condition.wait_for(lambda: not manager.dispatcher.queues, timeout=3)
    else:
        with closing(instance.database.get_connection()) as conn:
            conn.executemany("INSERT INTO topics(user_id,thread_id) VALUES(?,?)", [(123, 456), (124, 457)])
        monkeypatch.setattr(instance.bot, "send_message", unauthorized)
        job = api.post(base + "/broadcast", json={"text": "test"}).json()
        result = await_job(api, base + "/broadcast/" + job["task_id"])
        assert result["status"] == "error" and result["failed"] == 1
    assert len(attempts) == 1
    assert manager.row(bot["id"])["status"] == "error"
    assert len(alerts) == 1 and alerts[0][0] == bot["id"] and "Token" in alerts[0][1]
    assert webhook(api, bot, private_message(2)).status_code == 503


def test_shared_workers_clear_reactions_and_cancel_pending_timers(api, monkeypatch):
    bot = create_bot(api)
    manager = api.app.state.manager
    instance = manager.instances[bot["id"]]
    reactions = instance.reaction_ack
    reactions.delay = 0.03
    cleared = []
    done = Event()

    def react(chat_id, message_id, reaction):
        if not reaction:
            cleared.append((message_id, current_thread(), get_current_language()))
            if len(cleared) == 20:
                done.set()

    monkeypatch.setattr(instance.bot, "set_message_reaction", react)
    token = current_language_var.set("ja_JP")
    try:
        for number in range(20):
            reactions.ack(123, number)
    finally:
        current_language_var.reset(token)
    assert done.wait(3)
    assert [item[0] for item in cleared] == list(range(20))
    assert all(thread in manager.dispatcher.workers and language == "ja_JP"
               for _, thread, language in cleared)
    reactions.delay = 30
    reactions.ack(123, 20)
    manager.stop_bot(bot["id"])
    assert not manager.dispatcher.timers and not reactions._pending


def test_slow_reaction_cleanup_does_not_block_another_visitor(api, monkeypatch):
    bot = create_bot(api)
    engine = api.app.state.manager.instances[bot["id"]]
    cleared, release, other_sent = Event(), Event(), Event()

    def react(chat_id, reaction, **kw):
        if not reaction and chat_id == 123:
            cleared.set()
            assert release.wait(5)
        elif chat_id == 456 and reaction:
            other_sent.set()

    monkeypatch.setattr(engine.bot, "set_message_reaction", react)
    engine.reaction_ack.delay = 0.01
    engine.reaction_ack.ack(123, 1)
    with ThreadPoolExecutor(1) as pool:
        try:
            assert cleared.wait(3)
            other = pool.submit(engine.reaction_ack.ack, 456, 2)
            assert other_sent.wait(1)
        finally:
            release.set()
        other.result(timeout=3)


def test_pending_verification_locks_do_not_serialize_unrelated_visitors(api):
    bot = create_bot(api)
    captcha = api.app.state.manager.instances[bot["id"]].captcha_manager
    same, other = Event(), Event()

    def visit(user_id, reached):
        with captcha.user_lock(user_id):
            reached.set()

    with ThreadPoolExecutor(2) as pool:
        with captcha.user_lock(123):
            with captcha.user_lock(123):
                waiting = pool.submit(visit, 123, same)
                separate = pool.submit(visit, 123 + 256, other)
                assert other.wait(1) and not same.is_set()
        waiting.result(timeout=3)
        separate.result(timeout=3)
        assert same.is_set()


def test_mirror_waits_for_cleanup_of_the_same_message(api, monkeypatch):
    engine = api.app.state.manager.instances[create_bot(api)["id"]]
    clearing, release, mirrored = Event(), Event(), Event()
    actions = []

    def react(reaction, **kw):
        if not reaction:
            clearing.set()
            assert release.wait(5)
            actions.append("cleared")

    def mirror():
        engine.reaction_ack.release(123, 1)
        actions.append("mirrored")
        mirrored.set()

    monkeypatch.setattr(engine.bot, "set_message_reaction", react)
    engine.reaction_ack.delay = 0.01
    engine.reaction_ack.ack(123, 1)
    with ThreadPoolExecutor(1) as pool:
        try:
            assert clearing.wait(3)
            task = pool.submit(mirror)
            assert not mirrored.wait(0.1)
        finally:
            release.set()
        task.result(timeout=3)
    assert actions == ["cleared", "mirrored"]


def test_webhook_retries_are_deduplicated_only_after_successful_enqueue():
    seen = []
    started, release = Event(), Event()

    def process(bot_id, update):
        seen.append((bot_id, update.update_id))
        started.set()
        assert release.wait(3)

    dispatcher = MultiBotDispatcher(process, num_workers=1, max_pending=1)
    one, two = SimpleNamespace(update_id=1), SimpleNamespace(update_id=2)
    try:
        assert dispatcher.enqueue(1, one)
        assert started.wait(2)
        assert dispatcher.enqueue(1, one)
        assert dispatcher.enqueue(2, one)
        assert not dispatcher.enqueue(1, two)
        release.set()
        with dispatcher.condition:
            assert dispatcher.condition.wait_for(lambda: not dispatcher.queues, timeout=3)
        assert dispatcher.enqueue(1, two)
        assert dispatcher.enqueue(1, two)
    finally:
        release.set()
        dispatcher.stop()
    assert seen == [(1, 1), (2, 1), (1, 2)]


def test_long_running_update_cannot_be_evicted_by_another_busy_bot():
    started, release = Event(), Event()
    seen = []

    def process(bot_id, update):
        if bot_id == 1:
            seen.append(update.update_id)
            started.set()
            assert release.wait(10)

    dispatcher = MultiBotDispatcher(process, num_workers=1, max_pending=10002)
    try:
        update = SimpleNamespace(update_id=111)
        assert dispatcher.enqueue(1, update) and started.wait(3)
        for i in range(10000):
            assert dispatcher.enqueue(2, SimpleNamespace(update_id=i))
        assert dispatcher.enqueue(1, update)
        assert dispatcher.get_stats()["total_queued_messages"] == 10000
    finally:
        release.set()
        dispatcher.stop()
    assert seen == [111]


def test_due_reactions_run_before_a_busy_conversation_drains():
    started, release = Event(), Event()
    seen = []

    def process(bot_id, update):
        seen.append(update.update_id)
        if update.update_id == 0:
            started.set()
            assert release.wait(5)

    dispatcher = MultiBotDispatcher(process, num_workers=1)
    try:
        assert dispatcher.enqueue(1, SimpleNamespace(update_id=0)) and started.wait(3)
        for i in range(1, 101):
            assert dispatcher.enqueue(1, SimpleNamespace(update_id=i))
        assert dispatcher.call_later(2, 0, seen.append, "reaction")
        release.set()
        with dispatcher.condition:
            assert dispatcher.condition.wait_for(lambda: not dispatcher.queues and not dispatcher.timers, timeout=3)
    finally:
        release.set()
        dispatcher.stop()
    assert seen.index("reaction") < seen.index(100)
    assert [item for item in seen if item != "reaction"] == list(range(101))


@pytest.mark.parametrize("action", ["reload", "pause_during_route_refresh"])
def test_reload_drains_acknowledged_messages_before_replacing_instance(api, monkeypatch, action):
    bot = create_bot(api)
    manager = api.app.state.manager
    instance = manager.instances[bot["id"]]
    base = f"/api/bots/{bot['id']}"
    if action == "pause_during_route_refresh":
        other = api.post("/api/bots", json={"token": "900002:TEST_OTHER"}).json()
    started, release = Event(), Event()
    handled = []

    def process(update):
        if update.update_id == 1:
            started.set()
            assert release.wait(5)
        handled.append((update.update_id, instance._stopped))

    monkeypatch.setattr(instance, "process_update", process)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert webhook(api, bot, private_message(1)).status_code == 200
            assert started.wait(3)
            for number in range(2, 6):
                assert webhook(api, bot, private_message(number)).status_code == 200
            if action == "reload":
                reload_task = pool.submit(api.put, base, json={"language": "ja_JP"})
            else:
                reload_task = pool.submit(api.post, base + "/toggle", json={"enabled": False})
            dispatcher = manager.dispatcher
            with dispatcher.condition:
                assert dispatcher.condition.wait_for(
                    lambda: bot["id"] in dispatcher.blocked_bots, timeout=2)
            assert webhook(api, bot, private_message(6)).status_code == 503
            if action == "pause_during_route_refresh":
                manager.set_status(other["id"], "pending_group")
                assert not manager.routes[bot["bot_uid"]]["is_enabled"]
        finally:
            release.set()
        status = reload_task.result(timeout=5).json()["status"]
    assert handled == [(number, False) for number in range(1, 6)]
    assert instance._stopped
    if action == "reload":
        assert status == "running" and manager.instances[bot["id"]].language == "ja_JP"
    else:
        assert status == "stopped" and bot["id"] not in manager.instances
    assert manager.dispatcher.get_stats()["total_queued_messages"] == 0


def test_queued_broadcast_cannot_follow_bot_into_another_group(api, monkeypatch):
    bot = create_bot(api)
    manager = api.app.state.manager
    base = f"/api/bots/{bot['id']}"
    pending = []
    monkeypatch.setattr(manager.broadcasts.pool, "submit", lambda fn, *args: pending.append((fn, args)))
    job = api.post(base + "/broadcast", json={"text": "first group only"}).json()
    assert api.put(base, json={"group_id": -100099}).json()["status"] == "running"
    second = manager.instances[bot["id"]]
    with closing(second.database.get_connection()) as conn:
        conn.execute("INSERT INTO topics(user_id,thread_id) VALUES(123,456)")
    sent = []
    monkeypatch.setattr(second.bot, "send_message", lambda *a, **kw: sent.append(a))
    fn, args = pending.pop()
    fn(*args)
    status = api.get(base + "/broadcast/" + job["task_id"]).json()
    assert sent == []
    assert status["status"] == "cancelled"


def test_private_rejection_does_not_stop_other_visitors(api, monkeypatch):
    bot = create_bot(api)
    manager = api.app.state.manager
    instance = manager.instances[bot["id"]]
    next_message = Event()

    def process(update):
        if update.message.chat.id == 123:
            raise make_api_error("Forbidden: bot was blocked by the user", 403)
        next_message.set()

    monkeypatch.setattr(instance, "process_update", process)
    assert webhook(api, bot, private_message(1)).status_code == 200
    with manager.dispatcher.condition:
        assert manager.dispatcher.condition.wait_for(lambda: not manager.dispatcher.queues, timeout=3)
    assert manager.row(bot["id"])["status"] == "running"
    assert webhook(api, bot, private_message(2, 456)).status_code == 200
    assert next_message.wait(3)


def test_failed_webhook_registration_retries_delivery_after_recovery(api, monkeypatch):
    monkeypatch.setattr(TeleBot, "set_webhook", lambda *a, **kw: False)
    bot = create_bot(api)
    assert bot["status"] == "error"
    assert "Webhook" in bot["status_message"]
    assert webhook(api, bot, private_message(1)).status_code == 503
    monkeypatch.setattr(TeleBot, "set_webhook", lambda *a, **kw: True)
    manager = api.app.state.manager
    manager.reload_bot(bot["id"])
    delivered = Event()
    monkeypatch.setattr(manager.instances[bot["id"]], "process_update", lambda update: delivered.set())
    assert webhook(api, bot, private_message(1)).status_code == 200
    assert delivered.wait(3)


@pytest.mark.parametrize("error_code", [400, 403, 401])
def test_only_pinning_the_spam_notice_is_optional(api, monkeypatch, error_code):
    def reject_pin(*args, **kwargs):
        raise make_api_error("Could not pin message", error_code)

    monkeypatch.setattr(TeleBot, "pin_chat_message", reject_pin)
    bot = create_bot(api)
    manager = api.app.state.manager
    if error_code == 401:
        assert bot["status"] == "error" and bot["id"] not in manager.instances
    else:
        assert bot["status"] == "running"
        instance = manager.instances[bot["id"]]
        assert instance.database.get_setting("spam_topic") == "99"
        assert instance.cache.get("spam_topic_id") == 99


def test_failed_spam_topic_reset_keeps_previous_destination(api, monkeypatch):
    bot = create_bot(api)
    instance = api.app.state.manager.instances[bot["id"]]

    def refuse_creation(**kwargs):
        raise make_api_error("Cannot manage topics", 403)

    monkeypatch.setattr("telebot.apihelper.create_forum_topic", refuse_creation)
    path = f"/api/bots/{bot['id']}/reset-spam-topic"
    assert api.post(path).status_code == 502
    assert instance.database.get_setting("spam_topic") == "99"
    assert instance.cache.get("spam_topic_id") == 99
    monkeypatch.setattr("telebot.apihelper.create_forum_topic", lambda **kw: {"message_thread_id": 100})
    assert api.post(path).status_code == 200
    assert instance.database.get_setting("spam_topic") == instance.cache.get("setting_spam_topic") == "100"
    assert instance.cache.get("spam_topic_id") == 100


@pytest.mark.parametrize("step", ["send_message", "pin_chat_message"])
def test_spam_topic_reset_publishes_only_after_notice_succeeds(api, monkeypatch, step):
    bot = create_bot(api)
    instance = api.app.state.manager.instances[bot["id"]]
    monkeypatch.setattr("telebot.apihelper.create_forum_topic", lambda **kw: {"message_thread_id": 100})

    def fail(*a, **kw):
        raise make_api_error("Retry later", 429)

    monkeypatch.setattr(instance.bot, step, fail)
    assert api.post(f"/api/bots/{bot['id']}/reset-spam-topic").status_code == 502
    assert instance.database.get_setting("spam_topic") == "99"
    assert instance.cache.get("setting_spam_topic") == "99"
    assert instance.cache.get("spam_topic_id") == 99


def test_quota_is_checked_before_telegram_and_again_before_commit(api, monkeypatch):
    user = api.post("/api/admin/users", json={
        "username": "limited", "password": "limited-test-pass", "display_name": "Limited",
        "max_bots": 0}).json()
    login = api.post("/api/auth/login", json={"username": "limited", "password": "limited-test-pass"}).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    calls = []

    def validate(self):
        calls.append(True)
        with connection() as conn:
            conn.execute("UPDATE users SET max_bots=0 WHERE id=?", (user["id"],))
            conn.commit()
        return SimpleNamespace(id=900001, username="limited_bot", first_name="Limited")

    monkeypatch.setattr(TeleBot, "get_me", validate)
    body = {"token": "900001:TEST_LIMIT"}
    assert api.post("/api/bots", json=body, headers=headers).status_code == 409
    assert not calls
    assert api.put(f"/api/admin/users/{user['id']}", json={"max_bots": 1}).status_code == 200
    assert api.post("/api/bots", json=body, headers=headers).status_code == 409
    assert len(calls) == 1 and not api.get("/api/bots", headers=headers).json()


def test_disabled_owner_stops_all_their_bots_without_activating_paused_ones(api):
    user = api.post("/api/admin/users", json={
        "username": "owner", "password": "owner-test-pass", "display_name": "Owner"}).json()
    login = api.post("/api/auth/login", json={"username": "owner", "password": "owner-test-pass"}).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    active, paused = [api.post("/api/bots", headers=headers, json={
        "token": f"{i}:TEST_OWNER", "group_id": -100001}).json() for i in (900001, 900002)]
    api.post(f"/api/bots/{paused['id']}/toggle", headers=headers, json={"enabled": False}).raise_for_status()
    manager = api.app.state.manager
    path = f"/api/admin/users/{user['id']}"
    api.put(path, json={"is_active": False}).raise_for_status()
    assert not manager.instances and not manager.routes
    assert manager.row(active["id"])["status"] == "stopped"
    api.put(path, json={"is_active": True}).raise_for_status()
    assert set(manager.instances) == {active["id"]}
    assert manager.row(paused["id"])["status"] == "stopped"


def test_broadcast_rejected_after_bot_removed_from_group(api):
    bot = create_bot(api)
    manager = api.app.state.manager
    manager.capture_group(bot, SimpleNamespace(my_chat_member=SimpleNamespace(
        chat=SimpleNamespace(id=bot["group_id"]), new_chat_member=SimpleNamespace(status="kicked"))))
    assert manager.row(bot["id"])["status"] == "error"
    assert api.post(f"/api/bots/{bot['id']}/broadcast", json={"text": "test"}).status_code == 409


def await_job(api, path):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        job = api.get(path).json()
        if job["status"] not in ("running", "queued"):
            return job
        time.sleep(0.01)
    pytest.fail("Broadcast did not finish")


@pytest.mark.parametrize("pause", [True, False])
def test_broadcast_rate_limit_wait_can_be_cancelled_or_retried(api, monkeypatch, pause):
    bot = create_bot(api)
    manager = api.app.state.manager
    instance = manager.instances[bot["id"]]
    with closing(instance.database.get_connection()) as conn:
        conn.execute("INSERT INTO topics(user_id,thread_id) VALUES(123,456)")
    first_attempt = Event()
    calls = []

    def send(user_id, text, **kwargs):
        calls.append(user_id)
        if len(calls) == 1:
            failure = make_api_error("Too many requests", 429)
            failure.result_json["parameters"] = {"retry_after": 3 if pause else 0.01}
            first_attempt.set()
            raise failure

    monkeypatch.setattr(instance.bot, "send_message", send)
    base = f"/api/bots/{bot['id']}"
    job = api.post(base + "/broadcast", json={"text": "test"}).json()
    assert first_attempt.wait(3)
    if pause:
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(api.post, base + "/toggle", json={"enabled": False})
            assert task.result(timeout=2).json()["status"] == "stopped"
    result = await_job(api, base + "/broadcast/" + job["task_id"])
    assert result["status"] == ("cancelled" if pause else "completed")
    assert result["sent"] == (0 if pause else 1) and result["failed"] == 0
    assert calls == ([123] if pause else [123, 123])


def test_restart_restores_forwarding_in_both_directions_and_preserves_stopped_bots(api, monkeypatch):
    bot = create_bot(api)
    pending = api.post("/api/bots", json={"token": "900002:TEST_PENDING"}).json()
    paused = api.post("/api/bots", json={"token": "900003:TEST_PAUSED", "group_id": -100003}).json()
    api.post(f"/api/bots/{paused['id']}/toggle", json={"enabled": False}).raise_for_status()
    base = f"/api/bots/{bot['id']}"
    api.put(base + "/general", json={"time_zone": "Asia/Tokyo"}).raise_for_status()
    api.post(base + "/spam-keywords", json={"keywords": ["reserved"]}).raise_for_status()
    monkeypatch.setattr("src.handlers.message_handler.create_forum_topic",
                        lambda **kwargs: {"message_thread_id": 456})
    monkeypatch.setattr("src.utils.reaction_ack.ReactionAck.ack", lambda *a: None)
    messages = []

    def send(self, chat_id, text, **kwargs):
        messages.append((chat_id, kwargs.get("message_thread_id"), text))
        return SimpleNamespace(message_id=1000 + len(messages))

    monkeypatch.setattr(TeleBot, "send_message", send)
    assert webhook(api, bot, private_message(11)).status_code == 200
    manager = api.app.state.manager
    manager.shutdown()
    assert messages[-1] == (bot["group_id"], 456, "11")
    assert all(not worker.is_alive() for worker in manager.dispatcher.workers)
    registrations = []

    def register(self, **kwargs):
        registrations.append(kwargs["url"])
        return True

    monkeypatch.setattr(TeleBot, "set_webhook", register)
    with TestClient(create_app(), headers=dict(api.headers)) as restarted:
        manager = restarted.app.state.manager
        assert set(manager.instances) == {bot["id"]}
        assert {url.rsplit("/", 1)[1] for url in registrations} == {bot["bot_uid"], pending["bot_uid"]}
        assert manager.row(paused["id"])["status"] == "stopped"
        restored = manager.instances[bot["id"]]
        assert str(restored.time_zone) == "Asia/Tokyo"
        assert restored.keyword_detector.get_all_keywords() == ["reserved"]
        reply = {"update_id": 12, "message": {
            "message_id": 12, "message_thread_id": 456, "date": 1, "text": "reply",
            "from": {"id": 99, "first_name": "Support", "is_bot": False},
            "chat": {"type": "supergroup", "id": bot["group_id"]}}}
        assert webhook(restarted, bot, reply).status_code == 200
        with manager.dispatcher.condition:
            assert manager.dispatcher.condition.wait_for(lambda: not manager.dispatcher.queues, timeout=3)
        assert messages[-1] == (123, None, "reply")
        stats = restarted.get(base + "/stats").json()
        assert stats["incoming_today"] == stats["outgoing_today"] == 1


def test_failed_storage_initialization_rolls_back_creation(api, monkeypatch):
    def fail(path):
        raise OSError("Out of space")

    monkeypatch.setattr("platform_app.bot_manager.Database", fail)
    result = api.post("/api/bots", json={"token": "900001:TEST_TENANT_TOKEN"})
    assert result.status_code == 500
    with connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tenant_bots").fetchone()[0] == 0
    assert not api.app.state.manager.tenant_dir(1).exists()


def test_partial_storage_write_is_removed_before_retry(api):
    manager = api.app.state.manager

    def write_partial(directory):
        (directory / "storage.db").write_bytes(b"partial database")
        raise OSError("Out of space")

    with pytest.raises(HTTPException) as error:
        manager.create_bot({"id": 1}, "900001:TEST_TENANT_TOKEN", initialize_storage=write_partial)
    assert error.value.status_code == 500
    assert api.get("/api/bots").json() == []
    assert not manager.tenant_dir(1).exists()
    assert create_bot(api)["status"] == "running"


def test_new_tenants_release_migration_handles_and_share_no_data(api, monkeypatch):
    manager = api.app.state.manager
    first = create_bot(api)
    one = manager.instances[first["id"]]
    one.database.set_setting("default_message", "private greeting")
    one.keyword_detector.add_keyword("private word")
    with closing(one.database.get_connection()) as db:
        db.execute("INSERT INTO topics(user_id,thread_id) VALUES(123,456)")

    # Retain Python references so that only explicit close() releases a new tenant's handles.
    connections = []
    connect = sqlite3.connect

    def track(path, *args, **kwargs):
        if str(path).endswith("storage.db"):
            kwargs["check_same_thread"] = False
        conn = connect(path, *args, **kwargs)
        if str(path).endswith("storage.db"):
            connections.append(conn)
        return conn

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", track)
        second = api.post("/api/bots", json={"token": "900002:TEST_CLEAN_BOT", "group_id": -100002}).json()
    assert second["status"] == "running" and connections
    two = manager.instances[second["id"]]
    assert two.database.get_setting("default_message") is None
    assert two.keyword_detector.get_all_keywords() == []
    with closing(two.database.get_connection()) as db:
        assert db.execute("SELECT COUNT(*) FROM topics").fetchone() == (0,)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
    try:
        for conn in connections:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                _ = conn.in_transaction
    finally:
        for conn in connections:
            conn.close()


def test_missing_store_does_not_create_empty_data_or_break_other_bots(api):
    bot = create_bot(api, group=False)
    healthy = api.post("/api/bots", json={"token": "900002:TEST_OTHER"}).json()
    manager = api.app.state.manager
    directory = manager.tenant_dir(bot["id"])
    gc.collect()
    (directory / "storage.db").rename(directory / "saved.db")
    result = api.get("/api/bots")
    assert result.status_code == 200
    bots = {row["id"]: row for row in result.json()}
    assert bots[healthy["id"]]["stats"]["users"] == 0
    assert bots[bot["id"]]["stats"] is None
    assert bots[bot["id"]]["status"] == "error"
    for section in ("general", "visitors", "stats"):
        assert api.get(f"/api/bots/{bot['id']}/{section}").status_code == 503
    assert not (directory / "storage.db").exists()


def test_delete_after_message_delivery_removes_webhook_and_tenant_files(api, monkeypatch):
    bot = create_bot(api)
    manager = api.app.state.manager
    directory = manager.tenant_dir(bot["id"])
    base = f"/api/bots/{bot['id']}"
    api.post(base + "/visitors/123/ban").raise_for_status()
    assert webhook(api, bot, private_message(1)).status_code == 200
    with manager.dispatcher.condition:
        assert manager.dispatcher.condition.wait_for(lambda: not manager.dispatcher.queues, timeout=3)
    monkeypatch.setattr(TeleBot, "delete_webhook", lambda self: False)
    assert api.delete(base).status_code == 502
    assert directory.is_dir() and bot["id"] in manager.instances
    monkeypatch.setattr(TeleBot, "delete_webhook", lambda self: True)
    assert api.delete(base).status_code == 204
    assert api.get(base).status_code == 404
    assert bot["bot_uid"] not in manager.routes
    assert not directory.exists()


def test_user_deletion_cannot_orphan_a_concurrently_created_bot(api, monkeypatch):
    owner = api.post("/api/admin/users", json={
        "username": "leaving", "password": "example-passphrase", "display_name": "Leaving"}).json()
    manager = api.app.state.manager
    first = manager.create_bot(owner, "900001:TEST_FIRST", group_id=-100001)
    path = f"/api/admin/users/{owner['id']}"
    remove = manager.delete_bot
    started, release = Event(), Event()

    def slow_remove(bot_id):
        started.set()
        assert release.wait(10)
        remove(bot_id)

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as pool:
        patch.setattr(manager, "delete_bot", slow_remove)
        deleting = pool.submit(api.delete, path)
        try:
            assert started.wait(3)
            second = manager.create_bot(owner, "900002:TEST_SECOND", group_id=-100002)
        finally:
            release.set()
        assert deleting.result(timeout=5).status_code == 409
    assert first["id"] not in manager.instances
    assert manager.row(second["id"])["owner_id"] == owner["id"]
    assert second["id"] in manager.instances
    assert api.delete(path).status_code == 204
    assert second["id"] not in manager.instances
    assert second["bot_uid"] not in manager.routes
    assert not manager.tenant_dir(second["id"]).exists()


def test_user_deletion_rechecks_last_admin_after_webhook_cleanup(api, monkeypatch):
    acting = api.get("/api/auth/me").json()
    other = api.post("/api/admin/users", json={
        "username": "colleague", "password": "example-passphrase",
        "display_name": "Colleague", "role": "admin"}).json()
    manager = api.app.state.manager
    manager.create_bot(other, "900001:TEST_ADMIN")
    remove = manager.delete_bot

    def remove_and_demote_caller(bot_id):
        remove(bot_id)
        with connection() as conn:
            conn.execute("UPDATE users SET role='user' WHERE id=?", (acting["id"],))
            conn.commit()

    monkeypatch.setattr(manager, "delete_bot", remove_and_demote_caller)
    assert api.delete(f"/api/admin/users/{other['id']}").status_code == 409
    with connection() as conn:
        active = conn.execute("SELECT id FROM users WHERE role='admin' AND is_active=1").fetchall()
    assert [row["id"] for row in active] == [other["id"]]

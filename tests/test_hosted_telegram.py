"""Exercise Telegram's own handler chain alongside the hosted web controls."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from tests.helpers import make_api_error
from tests.test_platform_auth import client
from tests.test_platform_bots_api import api, create_bot
from tests.test_platform_lifecycle import await_job, private_message, webhook


def group_message(bot, number, text, thread_id=None):
    message = {"message_id": number, "date": 1, "text": text,
               "chat": {"type": "supergroup", "id": bot["group_id"]},
               "from": {"id": 99, "first_name": "Support", "is_bot": False}}
    if thread_id is not None:
        message["message_thread_id"] = thread_id
        message["is_topic_message"] = True
    return {"update_id": number, "message": message}


def menu_action(bot, number, action, message_id=5):
    message = group_message(bot, message_id, "Menu")["message"]
    return {"update_id": number, "callback_query": {
        "id": str(number), "chat_instance": "abc", "message": message,
        "from": message["from"], "data": json.dumps({"action": action})}}


def deliver(api, bot, update):
    assert webhook(api, bot, update).status_code == 200
    dispatcher = api.app.state.manager.dispatcher
    with dispatcher.condition:
        assert dispatcher.condition.wait_for(lambda: not dispatcher.queues, timeout=4)


@pytest.fixture
def hosted(api, monkeypatch):
    bot = create_bot(api)
    engine = api.app.state.manager.instances[bot["id"]]
    with closing(engine.database.get_connection()) as conn:
        conn.executemany("INSERT INTO topics(user_id,thread_id) VALUES(?,?)", [(123, 456), (222, 777)])
    monkeypatch.setattr(engine.bot, "answer_callback_query", lambda *a, **kw: True)
    monkeypatch.setattr(engine.bot, "delete_message", lambda *a, **kw: True)
    monkeypatch.setattr(engine.bot, "set_message_reaction", lambda *a, **kw: True)
    group = SimpleNamespace(id=bot["group_id"], type="supergroup")
    sent = []

    def send(chat_id, text, **kwargs):
        sent.append((chat_id, text))
        return SimpleNamespace(chat=group, message_id=100 + len(sent), message_thread_id=None)

    monkeypatch.setattr(engine.bot, "send_message", send)
    monkeypatch.setattr(engine.bot, "edit_message_text", lambda *a, **kw: SimpleNamespace(chat=group))
    return bot, engine, sent


@pytest.fixture
def opened_connections(hosted, monkeypatch):
    _, engine, _ = hosted
    connections = []
    connect = sqlite3.connect

    def track(path, *args, **kwargs):
        conn = connect(path, *args, **kwargs)
        if str(path) == engine.db_path:
            connections.append(conn)
        return conn

    monkeypatch.setattr(sqlite3, "connect", track)
    return connections


def test_captcha_help_and_connection_status_do_not_expose_keys(api, hosted, monkeypatch):
    bot, engine, _ = hosted
    path = f"/api/bots/{bot['id']}"
    assert api.get(path + '/captcha').json()['tguard_ready'] is False
    api.put(path + '/general', json={'tguard_api_url': 'https://guard.example',
                                    'tguard_api_key': 'local-test-secret'}).raise_for_status()
    response = api.get(path + '/captcha')
    assert response.json()['tguard_ready'] is True and 'local-test-secret' not in response.text
    edited = []
    monkeypatch.setattr(engine.bot, 'edit_message_text', lambda text, *a, **kw: edited.append(text))
    deliver(api, bot, menu_action(bot, 11, 'captcha_settings'))
    assert len(edited) == 1 and 'local-test-secret' not in edited[0]
    assert all(key in edited[0] for key in ['加法', '按钮', '表情', '问答', '贴纸', 'TGuard', '永久'])


def test_auto_response_uses_the_incoming_message_connection(api, hosted, opened_connections):
    bot, _, sent = hosted
    base = f"/api/bots/{bot['id']}"
    api.post(base + "/auto-responses", json={"key": "5", "value": "Welcome"}).raise_for_status()
    deliver(api, bot, private_message(5))
    assert (123, "Welcome") in sent
    assert api.get(base + "/stats").json()["incoming_today"] == 1
    assert len(opened_connections) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        _ = opened_connections[0].in_transaction


@pytest.mark.parametrize("kind", ["photo", "video", "document", "sticker"])
def test_unavailable_auto_response_media_still_forwards_the_visitor_message(api, hosted, monkeypatch, kind):
    bot, engine, sent = hosted
    base = f"/api/bots/{bot['id']}"
    api.post(base + "/auto-responses", json={"key": "5", "value": "old-media", "type": kind}).raise_for_status()
    attempts = []

    def unavailable(chat_id, **kwargs):
        attempts.append(chat_id)
        raise make_api_error("Wrong file identifier", 400)

    monkeypatch.setattr(engine.bot, "send_" + kind, unavailable)
    deliver(api, bot, private_message(5))
    assert attempts == [123]
    assert sent == [(bot["group_id"], "5")]
    assert api.get(base + "/stats").json()["incoming_today"] == 1
    with closing(engine.database.get_connection()) as conn:
        assert conn.execute("SELECT received_id,topic_id FROM messages").fetchall() == [(5, 456)]


def test_expired_token_during_auto_response_stops_the_bot_and_notifies_the_owner(api, hosted, monkeypatch):
    bot, engine, sent = hosted
    base = f"/api/bots/{bot['id']}"
    api.post(base + "/auto-responses", json={"key": "5", "value": "old-media", "type": "photo"}).raise_for_status()
    alerts = []
    api.app.state.manager.alert = lambda row, reason: alerts.append(row["id"])

    def unauthorized(*a, **kw):
        raise make_api_error("Unauthorized", 401)

    monkeypatch.setattr(engine.bot, "send_photo", unauthorized)
    deliver(api, bot, private_message(5))
    assert not sent and alerts == [bot["id"]]
    assert api.get(base).json()["status"] == "error"


@pytest.mark.parametrize("is_regex", [0, 1])
def test_legacy_invalid_schedule_skips_only_the_affected_rule(api, hosted, is_regex):
    bot, engine, sent = hosted
    with closing(engine.database.get_connection()) as conn:
        conn.executemany("INSERT INTO auto_response(key,value,is_regex,type,start_time,end_time) "
                         "VALUES('5',?,?,'text',?,?)", [("invalid", is_regex, "26:00", "04:00"),
                                                      ("later", is_regex, None, None)])
    deliver(api, bot, private_message(5))
    assert (123, "later") in sent
    assert (bot["group_id"], "5") in sent


def test_changing_captcha_invalidates_previous_button_and_issues_new_question(api, hosted, monkeypatch):
    bot, engine, _ = hosted
    path = f"/api/bots/{bot['id']}/captcha"
    api.put(path, json={'methods': ['button']}).raise_for_status()
    deliver(api, bot, private_message(55))
    previous = engine.captcha_manager.get_pending(123)
    assert previous['type'] == 'button'
    api.put(path, json={'methods': ['math']}).raise_for_status()
    button = private_message(previous['message_id'])['message']
    monkeypatch.setattr(engine.bot, 'copy_message', lambda **kw: SimpleNamespace(message_id=703))
    deliver(api, bot, {'update_id': 56, 'callback_query': {
        'id': 'old', 'chat_instance': 'abc', 'message': button, 'from': button['from'],
        'data': json.dumps({'action': 'verify_button', 'user_id': 123})}})
    assert api.get('/api/bots/1/visitors?q=123').json()['items'][0]['verified'] == 0
    deliver(api, bot, private_message(57))
    assert engine.captcha_manager.get_pending(123)['type'] == 'math'


def test_changing_validity_preserves_group_sticker_and_question_bank(api, hosted):
    bot, engine, _ = hosted
    path = f"/api/bots/{bot['id']}/captcha"
    current = {'methods': ['qa'], 'qa': [{'question': 'number?', 'answers': ['5']}]}
    api.put(path, json=current).raise_for_status()
    deliver(api, bot, menu_action(bot, 1, 'captcha_sticker_set'))
    update = group_message(bot, 2, '')
    update['message'].pop('text')
    update['message']['sticker'] = {'file_id': 'demo-file', 'file_unique_id': 'demo-unique', 'type': 'regular',
                                    'width': 200, 'height': 200, 'is_animated': False, 'is_video': False}
    deliver(api, bot, update)
    assert api.get(path).json()['sticker']['file_id'] == 'demo-file'
    api.put(path, json={'captcha_verification_days': 7}).raise_for_status()
    saved = api.get(path).json()
    assert saved['sticker']['file_id'] == 'demo-file'
    assert saved['methods'] == ['qa'] and saved['qa'][0]['answers'] == ['5']
    assert saved['captcha_verification_days'] == 7
    deliver(api, bot, menu_action(bot, 3, 'captcha_verification_days'))
    deliver(api, bot, group_message(bot, 4, '36501'))
    assert engine.database.get_setting('captcha_verification_days') == '7'
    deliver(api, bot, group_message(bot, 5, '30'))
    assert api.get(path).json()['captcha_verification_days'] == 30


def test_paused_manual_verification_clears_outstanding_challenge(api, hosted):
    bot, engine, _ = hosted
    base = f"/api/bots/{bot['id']}"
    api.put(base + '/captcha', json={'methods': ['button']}).raise_for_status()
    deliver(api, bot, private_message(1))
    assert engine.captcha_manager.get_pending(123)['type'] == 'button'
    api.post(base + '/toggle', json={'enabled': False}).raise_for_status()
    api.post(base + '/visitors/123/verify', json={'verified': True}).raise_for_status()
    api.post(base + '/toggle', json={'enabled': True}).raise_for_status()
    restarted = api.app.state.manager.instances[bot['id']]
    assert restarted.captcha_manager.get_pending(123) is None
    deliver(api, bot, private_message(2))
    assert api.get(base + '/stats').json()['incoming_today'] == 1


def test_changing_tguard_connection_invalidates_only_its_own_challenge(api, hosted):
    bot, engine, _ = hosted
    base = f"/api/bots/{bot['id']}"
    api.put(base + '/general', json={'tguard_api_url': 'https://one.example',
                                     'tguard_api_key': 'local'}).raise_for_status()
    config = {'methods': ['tguard', 'button']}
    api.put(base + '/captcha', json=config).raise_for_status()
    engine.captcha_manager.set_pending(123, 'tguard', message_id=5)
    engine.cache.set('tguard_token_123', 'test')
    engine.captcha_manager.set_pending(222, 'button', message_id=6)
    api.put(base + '/captcha', json={**config, 'captcha_verification_days': 7}).raise_for_status()
    assert engine.captcha_manager.get_pending(123)['type'] == 'tguard'
    api.put(base + '/general', json={'tguard_api_url': 'https://two.example'}).raise_for_status()
    assert engine.captcha_manager.get_pending(123) is None
    assert engine.cache.get('tguard_token_123') is None
    assert engine.captcha_manager.get_pending(222)['message_id'] == 6


def test_group_menu_never_echoes_short_tguard_key(api, hosted, monkeypatch):
    bot, engine, _ = hosted
    key = 'small' + 'key'
    api.put('/api/bots/1/general', json={'tguard_api_key': key}).raise_for_status()
    edits = []
    monkeypatch.setattr(engine.bot, 'edit_message_text', lambda text, *a, **kw: edits.append(text))
    deliver(api, bot, menu_action(bot, 11, 'tguard_api_settings'))
    assert len(edits) == 1 and key not in edits[0]


def test_group_menu_does_not_replace_working_tguard_with_incomplete_url(api, hosted):
    bot, engine, _ = hosted
    base = f"/api/bots/{bot['id']}"
    api.put(base + "/general", json={"tguard_api_url": "https://guard.example",
                                     "tguard_api_key": "test-only"}).raise_for_status()
    api.put(base + "/captcha", json={"methods": ["tguard"]}).raise_for_status()
    deliver(api, bot, menu_action(bot, 1, "set_tguard_api_url"))
    deliver(api, bot, group_message(bot, 2, "https://"))
    assert engine.cache.get("setting_tguard_api_url") == "https://guard.example"
    assert api.get(base + "/general").json()["tguard_api_url"] == "https://guard.example"
    deliver(api, bot, menu_action(bot, 3, "set_tguard_api_url"))
    deliver(api, bot, group_message(bot, 4, "https://guard2.example"))
    assert api.get(base + "/general").json()["tguard_api_url"] == "https://guard2.example"


def test_rule_editing_releases_all_connections(hosted, opened_connections):
    _, engine, _ = hosted
    manager = engine.auto_response_manager
    manager.add_auto_response("hello", "world", False, "text")
    record = manager.get_auto_responses_paginated()["responses"][0]
    assert manager.get_auto_response(record["id"])["key"] == "hello"
    assert manager.match_auto_response("hello")["response"] == "world"
    manager.delete_auto_response(record["id"])
    assert manager.match_auto_response("hello") is None
    assert opened_connections
    for conn in opened_connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            _ = conn.in_transaction


def test_topic_command_releases_its_tenant_connection(api, hosted, opened_connections):
    bot, _, _ = hosted
    deliver(api, bot, group_message(bot, 12, "/setnote Follow-up", 456))
    visitors = api.get(f"/api/bots/{bot['id']}/visitors?q=123").json()
    assert visitors["items"][0]["note"] == "Follow-up"
    assert opened_connections
    for conn in opened_connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            _ = conn.in_transaction


def test_topic_reply_does_not_consume_admin_input(api, hosted):
    bot, engine, sent = hosted
    deliver(api, bot, menu_action(bot, 1, "edit_default_msg"))
    deliver(api, bot, group_message(bot, 2, "Reply for visitor", 456))
    deliver(api, bot, group_message(bot, 3, "New welcome"))
    assert (123, "Reply for visitor") in sent
    assert engine.database.get_setting("default_message") == "New welcome"
    assert engine.cache.get("setting_default_message") == "New welcome"
    deliver(api, bot, menu_action(bot, 4, "empty_default_msg"))
    assert engine.database.get_setting("default_message") is None
    assert engine.cache.get("setting_default_message") is None


def test_opening_a_new_admin_prompt_replaces_the_previous_one(api, hosted):
    bot, engine, sent = hosted
    deliver(api, bot, menu_action(bot, 1, "edit_default_msg"))
    deliver(api, bot, menu_action(bot, 2, "broadcast_message"))
    deliver(api, bot, group_message(bot, 3, "Preview only"))
    assert engine.cache.get("broadcast_content") == "Preview only"
    assert engine.database.get_setting("default_message") is None
    assert sent[-1] == (bot["group_id"], "Preview only")


def test_back_to_admin_menu_cancels_pending_input(api, hosted):
    bot, engine, _ = hosted
    deliver(api, bot, menu_action(bot, 1, "edit_default_msg"))
    deliver(api, bot, menu_action(bot, 2, "menu"))
    deliver(api, bot, group_message(bot, 3, "Ordinary group message"))
    assert engine.database.get_setting("default_message") is None


def test_expired_admin_prompt_never_saves_unrelated_group_text(api, hosted):
    bot, engine, _ = hosted
    deliver(api, bot, menu_action(bot, 1, "edit_default_msg"))
    engine.cache.delete(engine.admin_handler.OPERATOR_CACHE_KEY)
    deliver(api, bot, group_message(bot, 2, "Unrelated text"))
    assert engine.database.get_setting("default_message") is None


def test_clearing_web_welcome_message_restores_start_reply(api, hosted):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/general"
    api.put(path, json={"default_message": "Welcome"}).raise_for_status()
    result = api.put(path, json={"default_message": "  "})
    result.raise_for_status()
    start = private_message(1)
    start["message"]["text"] = "/start"
    deliver(api, bot, start)
    assert sent and sent[-1][0] == 123 and sent[-1][1].strip()
    assert result.json()["default_message"] is None
    assert engine.cache.get("setting_default_message") is None


def test_old_delete_button_cannot_delete_replacement_question(api, hosted, monkeypatch):
    bot, engine, _ = hosted
    path = '/api/bots/1/captcha'
    buttons = []

    def edit(*args, **kwargs):
        for row in kwargs['reply_markup'].keyboard:
            for button in row:
                if json.loads(button.callback_data)['action'] == 'captcha_qa_del':
                    buttons.append(button.callback_data)

    monkeypatch.setattr(engine.bot, 'edit_message_text', edit)
    api.put(path, json={'methods': ['qa'], 'qa': [{'question': 'Old', 'answers': ['a']}]}).raise_for_status()
    deliver(api, bot, menu_action(bot, 1, 'captcha_qa_settings'))
    new = [{'id': 1, 'question': 'New', 'answers': ['b']}]
    api.put(path, json={'qa': new}).raise_for_status()
    for number, expected in ((2, new), (3, [])):
        click = menu_action(bot, number, 'captcha_qa_del')
        click['callback_query']['data'] = buttons[-1]
        assert len(buttons[-1].encode()) <= 64
        deliver(api, bot, click)
        assert api.get(path).json()['qa'] == expected
    assert api.get(path).json()['methods'] == []


def test_stale_form_conflicts_only_with_edited_settings(api, hosted):
    path = '/api/bots/1/captcha'
    old = api.get(path).json()
    latest = api.put(path, json={'qa': [{'question': 'Keep', 'answers': ['yes']}]}).json()
    result = api.put(path, json={'qa': [{'question': 'Overwrite', 'answers': ['no']}],
                                 'captcha_verification_days': 14, 'expected': {'qa': old['qa']}})
    assert result.status_code == 409 and '题库' in result.json()['detail']
    assert api.get(path).json()['captcha_verification_days'] == old['captcha_verification_days']
    saved = api.put(path, json={'captcha_verification_days': 7, 'expected': old}).raise_for_status().json()
    assert saved['qa'] == latest['qa'] and saved['captcha_verification_days'] == 7

    general = '/api/bots/1/general'
    previous = api.get(general).json()
    api.put(general, json={'tguard_api_url': 'https://new.example'}).raise_for_status()
    saved = api.put(general, json={'default_message': 'Hello', 'expected': previous}).raise_for_status().json()
    assert saved['tguard_api_url'] == 'https://new.example'
    # An old key must not be paired with another administrator's new endpoint.
    assert api.put(general, json={'tguard_api_key': 'local', 'expected': previous}).status_code == 409
    assert api.get(general).json() == saved


def test_switching_sticker_mode_keeps_target_ids(api, hosted):
    path = '/api/bots/1/captcha'
    target = {'mode': 'match', 'file_id': 'demo', 'file_unique_id': 'demo-unique'}
    api.put(path, json={'methods': ['sticker'], 'sticker': target}).raise_for_status()
    api.put(path, json={'sticker': {'mode': 'any'}}).raise_for_status()
    saved = api.put(path, json={'sticker': {'mode': 'match'}}).raise_for_status().json()
    assert saved['sticker'] == target


@pytest.mark.parametrize('section,failed_key,changes', [
    ('captcha', 'captcha_verification_days', {'methods': ['button'], 'captcha_verification_days': 7}),
    ('general', 'tguard_api_key', {'tguard_api_url': 'https://new.example', 'tguard_api_key': 'local'}),
])
def test_failed_second_write_keeps_settings_and_challenges(api, hosted, section, failed_key, changes):
    _, engine, _ = hosted
    path = '/api/bots/1/' + section
    initial = api.get(path).json()
    keys = ['setting_captcha', 'setting_tguard_api_url', 'captcha_revision_button', 'captcha_revision_tguard']
    cached = [engine.cache.get(k) for k in keys]
    with closing(engine.database.get_connection()) as conn:
        conn.execute(f"""CREATE TRIGGER stop_update BEFORE UPDATE OF value ON settings
                        WHEN OLD.key='{failed_key}' BEGIN SELECT RAISE(ABORT,'write failed'); END""")
    result = api.put(path, json=changes)
    assert result.status_code == 503
    assert api.get(path).json() == initial
    assert [engine.cache.get(k) for k in keys] == cached


def test_keyword_delete_confirmation_cannot_follow_a_shifted_list_index(api, hosted, monkeypatch):
    bot, engine, _ = hosted
    path = f"/api/bots/{bot['id']}/spam-keywords"
    api.post(path, json={"keywords": ["first", "keep"]}).raise_for_status()
    buttons = {}

    def edit(*args, **kwargs):
        for row in kwargs["reply_markup"].keyboard:
            for button in row:
                assert len(button.callback_data.encode()) <= 64
                data = json.loads(button.callback_data)
                buttons.setdefault(data["action"], button.callback_data)

    monkeypatch.setattr(engine.bot, "edit_message_text", edit)
    deliver(api, bot, menu_action(bot, 1, "view_spam_keywords"))
    select = menu_action(bot, 2, "select_spam_keyword")
    select["callback_query"]["data"] = buttons["select_spam_keyword"]
    deliver(api, bot, select)
    confirm = menu_action(bot, 4, "delete_spam_keyword")
    confirm["callback_query"]["data"] = buttons["delete_spam_keyword"]
    api.request("DELETE", path, json={"keywords": ["first"]}).raise_for_status()
    deliver(api, bot, menu_action(bot, 3, "view_spam_keywords", message_id=7))
    deliver(api, bot, confirm)
    assert api.get(path).json() == ["keep"]

    buttons.clear()
    deliver(api, bot, menu_action(bot, 5, "view_spam_keywords"))
    for number, action in enumerate(("select_spam_keyword", "delete_spam_keyword"), 6):
        click = menu_action(bot, number, action)
        click["callback_query"]["data"] = buttons[action]
        deliver(api, bot, click)
    assert api.get(path).json() == []


@pytest.mark.parametrize("kind", ["text", "photo", "document", "video", "sticker"])
def test_group_broadcast_excludes_blocked_and_duplicate_visitors(api, hosted, monkeypatch, kind):
    bot, engine, sent = hosted
    base = f"/api/bots/{bot['id']}"
    api.post(base + "/visitors/222/ban").raise_for_status()
    with closing(engine.database.get_connection()) as conn:
        conn.execute("INSERT INTO topics(user_id,thread_id) VALUES(123,789)")
    engine.cache.set("broadcast_content", "sample")
    engine.cache.set("broadcast_content_type", kind)
    if kind != "text":
        monkeypatch.setattr(engine.bot, "send_" + kind, lambda uid, data: sent.append((uid, data)))
    deliver(api, bot, menu_action(bot, 1, "confirm_broadcast"))
    jobs = api.app.state.manager.broadcasts.jobs
    assert len(jobs) == 1, sent
    job = await_job(api, base + "/broadcast/" + next(iter(jobs)))
    assert job["status"] == "completed" and job["total"] == job["sent"] == 1
    assert [(uid, body) for uid, body in sent if uid > 0] == [(123, "sample")]
    assert engine.cache.get("broadcast_content") is None


def test_visitor_pagination_counts_each_user_once_and_matches_literal_tags(api, hosted):
    bot, engine, _ = hosted
    base = f"/api/bots/{bot['id']}"
    with closing(engine.database.get_connection()) as conn:
        conn.execute("INSERT INTO topics(user_id,thread_id) VALUES(123,789)")
        conn.executemany("INSERT INTO user_tags(user_id,tag) VALUES(?,?)",
                         [(123, "team_a"), (222, "teamXa")])
    results = api.get(base + "/visitors").json()
    assert results["total"] == api.get(base + "/stats").json()["users"] == 2
    assert sorted(row["user_id"] for row in results["items"]) == [123, 222]
    matches = api.get(base + "/visitors", params={"q": "#team_a"}).json()
    assert matches["total"] == 1 and matches["items"][0]["user_id"] == 123


def test_literal_tag_search_and_exact_broadcast_preview(api, hosted):
    bot, engine, _ = hosted
    base = f"/api/bots/{bot['id']}"
    with closing(engine.database.get_connection()) as conn:
        conn.execute("INSERT INTO topics(user_id,thread_id) VALUES(333,888)")
        conn.executemany("INSERT INTO user_tags(user_id,tag) VALUES(?,?)",
                         [(123, "team_a"), (222, "teamXa"), (333, "team_a2")])
    search = api.get(base + "/visitors", params={"q": "#team_a"}).json()
    assert sorted(row["user_id"] for row in search["items"]) == [123, 333]
    exact = api.get(base + "/visitors", params={"tag": "team_a", "banned": False}).json()
    assert exact["total"] == 1 and exact["items"][0]["user_id"] == 123


def test_stale_web_broadcast_cannot_target_the_replacement_group(api, hosted):
    bot, _, _ = hosted
    base = f"/api/bots/{bot['id']}"
    assert api.put(base, json={"group_id": -100099}).json()["status"] == "running"
    delivery = api.post(base + "/broadcast", json={"text": "Only for original group", "group_id": bot["group_id"]})
    assert delivery.status_code == 409
    assert not api.app.state.manager.broadcasts.jobs


def test_tagged_broadcast_reaches_only_distinct_unblocked_exact_matches(api, hosted):
    bot, engine, sent = hosted
    base = f"/api/bots/{bot['id']}"
    with closing(engine.database.get_connection()) as conn:
        conn.executemany("INSERT INTO topics(user_id,thread_id) VALUES(?,?)", [(123, 789), (333, 888)])
        conn.executemany("INSERT INTO user_tags(user_id,tag) VALUES(?,?)",
                         [(123, "staff"), (222, "staff_extra"), (333, "staff")])
    api.post(base + "/visitors/333/ban").raise_for_status()
    req = {"text": "Staff only", "tag_filter": "staff", "group_id": bot["group_id"]}
    result = api.post(base + "/broadcast", json=req).raise_for_status().json()
    job = await_job(api, base + "/broadcast/" + result["task_id"])
    assert job["total"] == job["sent"] == 1 and sent == [(123, "Staff only")]


def test_confirm_during_a_web_broadcast_does_not_send_a_second_job(api, hosted, monkeypatch):
    bot, engine, sent = hosted
    service = api.app.state.manager.broadcasts
    pending = []
    monkeypatch.setattr(service.pool, "submit", lambda fn, *args: pending.append((fn, args)))
    api.post(f"/api/bots/{bot['id']}/broadcast", json={"text": "first"}).raise_for_status()
    engine.cache.set("broadcast_content", "second")
    engine.cache.set("broadcast_content_type", "text")
    deliver(api, bot, menu_action(bot, 1, "confirm_broadcast"))
    assert not [uid for uid, _ in sent if uid > 0]
    assert len(pending) == 1
    assert engine.cache.get("broadcast_content") == "second"


def test_previous_preview_cannot_send_or_cancel_a_newer_draft(api, hosted):
    bot, engine, sent = hosted
    for step, text in [(1, "first"), (3, "second")]:
        deliver(api, bot, menu_action(bot, step, "broadcast_message"))
        deliver(api, bot, group_message(bot, step + 1, text))
        assert sent[-1] == (bot["group_id"], text)
        if step == 1:
            first = engine.cache.get("broadcast_preview_id")
    second = engine.cache.get("broadcast_preview_id")
    assert first and second and first != second
    deliver(api, bot, menu_action(bot, 5, "confirm_broadcast", first))
    deliver(api, bot, menu_action(bot, 6, "cancel_broadcast", first))
    service = api.app.state.manager.broadcasts
    assert not service.jobs
    assert engine.cache.get("broadcast_content") == "second"
    deliver(api, bot, menu_action(bot, 7, "confirm_broadcast", second))
    assert len(service.jobs) == 1
    result = await_job(api, f"/api/bots/{bot['id']}/broadcast/" + next(iter(service.jobs)))
    assert result["status"] == "completed" and result["sent"] == 2
    assert sorted((uid, msg) for uid, msg in sent if uid > 0) == [(123, "second"), (222, "second")]


def test_confirm_in_flight_at_reload_never_sends_to_the_new_group(api, hosted, monkeypatch):
    bot, engine, sent = hosted
    manager = api.app.state.manager
    service = manager.broadcasts
    reload_started, continue_reload = Event(), Event()
    worker_started = Event()
    original = service._run

    def execute(*args):
        worker_started.set()
        original(*args)

    monkeypatch.setattr(service, "_run", execute)
    cancel = service.cancel

    def begin_reload(bot_id):
        cancel(bot_id)
        reload_started.set()
        assert continue_reload.wait(8)

    monkeypatch.setattr(service, "cancel", begin_reload)
    engine.cache.set("broadcast_content", "old group only")
    engine.cache.set("broadcast_content_type", "text")
    with ThreadPoolExecutor(max_workers=1) as pool:
        switch = pool.submit(api.put, f"/api/bots/{bot['id']}", json={"group_id": -100002})
        try:
            assert reload_started.wait(3)
            deliver(api, bot, menu_action(bot, 1, "confirm_broadcast"))
            assert worker_started.wait(3)
        finally:
            continue_reload.set()
        assert switch.result(timeout=6).json()["status"] == "running"
        assert manager.instances[bot["id"]].group_id == -100002
    result = await_job(api, f"/api/bots/{bot['id']}/broadcast/" + next(iter(service.jobs)))
    assert result["status"] == "cancelled" and not result["sent"]
    assert not [uid for uid, _ in sent if uid > 0]

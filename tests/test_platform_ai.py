"""Exercise AI settings through the hosted API and real Telegram dispatcher."""

import asyncio
from contextlib import closing
import json
from types import SimpleNamespace

import httpx
import pytest

from platform_app.db import connection
from platform_app.ai import Prediction
from platform_app.security import create_access_token, decrypt_bot_token
from tests.helpers import make_api_error
from tests.test_hosted_telegram import deliver, group_message, hosted
from tests.test_platform_auth import client
from tests.test_platform_bots_api import api
from tests.test_platform_lifecycle import private_message


KEY = 'private-test-key'


def settings(**changes):
    return {'config': changes, 'revision': 0, 'api_key': KEY}


@pytest.fixture
def provider(monkeypatch):
    calls, answers = [], []

    def respond(request):
        calls.append((str(request.url), {'headers': request.headers, 'json': json.loads(request.content)}))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json={
            'choices': [{'message': {'content': json.dumps(answer)}}]})

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr('platform_app.ai.AsyncClient', client)
    return calls, answers


def inbound(number, text, uid=123):
    update = private_message(number, uid)
    update['message']['text'] = text
    return update


def test_secret_lifecycle_and_service_binding(api, hosted, provider):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    default = api.get(path).json()
    assert not default['has_key'] and not default['config']['moderation'] and not default['config']['translation']
    deliver(api, bot, inbound(10, 'regular'))
    assert not provider[0] and sent == [(bot['group_id'], 'regular')]
    for invalid in [dict(threshold=101), dict(admin_language='ignore instructions'),
                    dict(base_url='https://unlisted.invalid'), dict(moderation='yes')]:
        result = api.put(path, json=settings(**invalid))
        assert result.status_code == 422 and KEY not in result.text
    body = settings(moderation=True)
    response = api.put(path, json=body)
    assert response.status_code == 200 and KEY not in response.text
    assert KEY not in api.get(path).text
    assert api.put(path, json=body).status_code == 409
    with connection() as db:
        row = db.execute('SELECT * FROM bot_ai').fetchone()
        assert KEY not in str(tuple(row)) and decrypt_bot_token(row['encrypted_key']) == KEY
    body.pop('api_key')
    body['revision'] = 1
    body['config']['base_url'] = default['urls'][1]
    assert api.put(path, json=body).status_code == 422
    assert api.post(path + '/test', json=body).status_code == 422
    assert not provider[0]
    body['config']['base_url'] = default['urls'][0]
    provider[1].append({'score': 7})
    assert api.post(path + '/test', json=body).status_code == 200
    assert api.get(path).json()['revision'] == 1
    assert provider[0][0][1]['headers']['Authorization'] == 'Bearer ' + KEY
    body.update(config={}, clear_key=True)
    assert not api.put(path, json=body).json()['has_key']
    assert engine.message_handler.ai is None


def test_translation_remembers_language_per_visitor_and_escapes_html(api, hosted, provider):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(moderation=True, translation=True)).raise_for_status()
    calls, answers = provider
    answers.extend([{'score': 2, 'language': 'en', 'translation': '你好 <a> &'},
                    {'score': 0, 'language': 'ja', 'translation': '早安'},
                    {'language': 'zh', 'translation': 'Hello!'},
                    {'language': 'zh', 'translation': 'こんにちは'}])
    deliver(api, bot, inbound(10, 'hello'))
    deliver(api, bot, inbound(11, 'おはよう', 222))
    deliver(api, bot, group_message(bot, 12, '你好', 456))
    deliver(api, bot, group_message(bot, 13, '您好', 777))
    assert len(calls) == 4
    assert sent == [(bot['group_id'], 'hello\n\n🌐 你好 &lt;a&gt; &amp;'),
                    (bot['group_id'], 'おはよう\n\n🌐 早安'),
                    (123, '你好\n\n🌐 Hello!'), (222, '您好\n\n🌐 こんにちは')]
    for (url, args), target in zip(calls, ['zh', 'zh', 'en', 'ja']):
        assert url == 'https://api.openai.com/v1/chat/completions'
        assert f'into {target},' in args['json']['messages'][0]['content']
    assert 'score:' not in calls[-1][1]['json']['messages'][0]['content']
    with closing(engine.database.get_connection()) as db:
        assert db.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 4


def held_reasons(api, bot):
    rows = api.get(f"/api/bots/{bot['id']}/inbox/messages", params={"kind": "hold"}).raise_for_status().json()
    return {item["body"]: item["reason"] for item in rows["items"]}


def test_threshold_and_edited_ad_go_to_spam_without_overwriting_original(api, hosted, provider, monkeypatch):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(moderation=True, threshold=85)).raise_for_status()
    calls, answers = provider
    answers.extend([{'score': 84}, {'score': 85}, {'score': 99}])
    topics, edits = [], []

    def send(chat_id, text, **kwargs):
        topics.append(kwargs['message_thread_id'])
        sent.append(text)
        return SimpleNamespace(message_id=100 + len(sent))

    monkeypatch.setattr(engine.bot, 'send_message', send)
    monkeypatch.setattr(engine.bot, 'edit_message_text', lambda **kw: edits.append(kw))
    deliver(api, bot, inbound(10, 'question'))
    deliver(api, bot, inbound(11, 'ad'))
    deliver(api, bot, {'update_id': 12, 'edited_message': inbound(10, 'edited ad')['message']})
    assert len(calls) == 3 and not edits
    assert topics == [456] and sent == ['question']
    assert held_reasons(api, bot) == {'ad': 'AI · 85%', 'edited ad': 'AI · 99%'}
    assert api.get(path.replace('/ai', '/stats')).json()['incoming_today'] == 1


def test_caption_and_fixed_reply_language(api, hosted, provider, monkeypatch):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(translation=True, visitor_language='fr')).raise_for_status()
    calls, answers = provider
    answers.extend([{'language': 'en', 'translation': '订单'}, {'language': 'zh', 'translation': 'Merci'}])
    photos = []
    monkeypatch.setattr(engine.bot, 'send_photo', lambda **kw: photos.append(kw) or SimpleNamespace(message_id=77))
    photo = private_message(10)
    photo['message'].pop('text')
    photo['message'].update(photo=[dict(file_id='image', file_unique_id='photo', width=20, height=20)],
                            caption='order')
    deliver(api, bot, photo)
    deliver(api, bot, group_message(bot, 11, '谢谢', 456))
    assert photos[0]['caption'] == 'order\n\n🌐 订单'
    assert calls[0][1]['json']['messages'][1]['content'] == 'order'
    assert 'into fr,' in calls[1][1]['json']['messages'][0]['content']
    assert sent[-1] == (123, '谢谢\n\n🌐 Merci')


def test_fail_open_and_keyword_priority(api, hosted, provider):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}"
    api.put(path + '/ai', json=settings(moderation=True, translation=True)).raise_for_status()
    calls, answers = provider
    answers.extend([httpx.ReadTimeout('timeout'), {'score': '90'}, {'score': 2, 'language': 'en'}])
    for i in range(3):
        deliver(api, bot, inbound(i + 10, 'original'))
    assert sent == [(bot['group_id'], 'original')] * 3
    api.post(path + '/spam-keywords', json={'keywords': 'local-filter'}).raise_for_status()
    deliver(api, bot, inbound(20, 'local-filter'))
    assert len(calls) == 3 and len(sent) == 3
    assert 'local-filter' in held_reasons(api, bot)


def test_ai_isolated_by_owner_and_bot_after_restart(api, hosted, provider):
    bot, engine, _ = hosted
    base = f"/api/bots/{bot['id']}"
    path = base + '/ai'
    second = api.post('/api/bots', json={'token': '900002:TEST_SECOND_TOKEN', 'group_id': -100002})
    second.raise_for_status()
    second_id = second.json()['id']
    api.put(path, json=settings(moderation=True, threshold=78)).raise_for_status()
    with connection() as db:
        uid = db.execute("INSERT INTO users(display_name,created_at) VALUES('other',1)").lastrowid
        db.commit()
    headers = {'Authorization': 'Bearer ' + create_access_token(uid)}
    assert api.get(path, headers=headers).status_code == 404
    assert api.put(path, headers=headers, json=settings()).status_code == 404
    assert api.post(path + '/test', headers=headers, json=settings()).status_code == 404
    assert not provider[0]
    for enabled in (False, True):
        api.post(base + '/toggle', json={'enabled': enabled}).raise_for_status()
    engines = api.app.state.manager.instances
    restarted = engines[bot['id']]
    assert restarted is not engine and restarted.message_handler.ai.config.threshold == 78
    assert restarted.message_handler.ai.key == KEY
    assert engines[second_id].message_handler.ai is None
    assert not api.get(f'/api/bots/{second_id}/ai').json()['has_key']


def test_same_language_no_duplicate_and_edits_refresh_translation(api, hosted, provider, monkeypatch):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(translation=True)).raise_for_status()
    calls, answers = provider
    answers.extend([{'language': 'zh', 'translation': '重复'},
                    {'language': 'en', 'translation': '第二版'},
                    {'language': 'zh', 'translation': 'Received'},
                    {'language': 'zh', 'translation': 'Confirmed'}])
    edits = []
    monkeypatch.setattr(engine.bot, 'edit_message_text', lambda **kw: edits.append(kw))
    deliver(api, bot, inbound(41, '中文'))
    deliver(api, bot, {'update_id': 42, 'edited_message': inbound(41, 'version two')['message']})
    deliver(api, bot, group_message(bot, 43, '收到', 456))
    deliver(api, bot, {'update_id': 44, 'edited_message': group_message(bot, 43, '确认', 456)['message']})
    assert len(calls) == 4 and sent[0] == (bot['group_id'], '中文')
    assert edits[0]['chat_id'] == bot['group_id'] and '🌐 第二版' in edits[0]['text']
    assert edits[1]['chat_id'] == 123 and '🌐 Confirmed' in edits[1]['text']


def test_custom_endpoint_test_save_and_use(api, hosted, provider, monkeypatch):
    bot, _, _ = hosted
    path = f"/api/bots/{bot['id']}/ai"
    calls, answers = provider
    answers.extend([{'score': 1}, {'score': 2}])
    address = '93.184.216.34'

    async def lookup(self, host, port, **kwargs):
        assert (host, port) == ('ai.gateway.com', 8443)
        return [(2, 1, 6, '', (address, port))]

    monkeypatch.setattr(asyncio.BaseEventLoop, 'getaddrinfo', lookup)
    url = 'https://ai.gateway.com:8443/v1'
    body = settings(base_url=url + '/chat/completions/', moderation=True)
    api.post(path + '/test', json=body).raise_for_status()
    saved = api.put(path, json=body).raise_for_status().json()
    assert saved['config']['base_url'] == url and not saved['warning']
    deliver(api, bot, inbound(10, 'hello'))
    assert len(calls) == 2
    assert calls[0][0] == 'https://93.184.216.34:8443/v1/chat/completions'
    assert calls[0][1]['headers']['host'] == 'ai.gateway.com:8443'
    assert api.post(path + '/test', json={'revision': 1, 'config': {}}).status_code == 422
    address = '127.0.0.1'
    assert api.post(path + '/test', json={'revision': 1, 'config': saved['config']}).status_code == 502
    assert len(calls) == 2


def test_operator_preset_and_sanitized_errors(api, hosted, provider, monkeypatch):
    bot, _, _sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    url = 'https://ai.example/v1'
    monkeypatch.setenv('AI_BASE_URLS', f'{url}/,http://insecure.example,https://bad@example.com')
    assert api.get(path).json()['urls'][-1] == url
    calls, answers = provider
    answers.append(httpx.ReadTimeout(KEY))
    response = api.post(path + '/test', json=settings(base_url=url, model='custom'))
    assert response.status_code == 504 and KEY not in response.text
    assert calls[0][0] == url + '/chat/completions'
    assert not api.get(path).json()['has_key']


@pytest.mark.parametrize('bad_translation', [{}, {'language': 'unknown', 'translation': None}])
def test_valid_ad_score_survives_a_missing_or_malformed_translation(api, hosted, provider, bad_translation):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(moderation=True, translation=True)).raise_for_status()
    provider[1].append({'score': 99, **bad_translation})
    deliver(api, bot, inbound(10, 'unsolicited ad'))
    assert not sent and held_reasons(api, bot) == {'unsolicited ad': 'AI · 99%'}
    with closing(engine.database.get_connection()) as db:
        assert not db.execute('SELECT 1 FROM messages WHERE received_id=10').fetchall()


def test_local_keyword_in_media_caption_never_reaches_provider(api, hosted, provider, monkeypatch):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}"
    api.put(path + '/ai', json=settings(moderation=True, translation=True)).raise_for_status()
    api.post(path + '/spam-keywords', json={'keywords': 'blocked'}).raise_for_status()
    photos = []
    monkeypatch.setattr(engine.bot, 'send_photo', lambda **kw: photos.append(kw) or SimpleNamespace(message_id=87))
    update = private_message(10)
    update['message'].pop('text')
    update['message'].update(photo=[dict(file_id='image', file_unique_id='photo', width=20, height=20)],
                             caption='Blocked ad')
    deliver(api, bot, update)
    assert provider[0] == []
    assert not photos and not sent
    assert 'blocked' in held_reasons(api, bot)['Blocked ad'].lower()


@pytest.mark.parametrize('deleted', [False, True])
def test_first_translation_after_captcha_requires_successful_live_copy(api, hosted, provider, monkeypatch, deleted):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}"
    api.put(path + '/ai', json=settings(translation=True)).raise_for_status()
    api.put(path + '/captcha', json={'methods': ['math']}).raise_for_status()
    copies = []

    def copy(**kw):
        copies.append(kw)
        if deleted:
            raise make_api_error('Bad Request: message to copy not found')
        return SimpleNamespace(message_id=703)

    monkeypatch.setattr(engine.bot, 'copy_message', copy)
    deliver(api, bot, inbound(10, 'hello'))
    assert not provider[0]
    provider[1].append({'language': 'en', 'translation': '你好'})
    answer = engine.captcha_manager.get_pending(123)['answer']
    deliver(api, bot, inbound(11, str(answer)))
    assert len(copies) == 1 and copies[0]['message_id'] == 10
    assert len(provider[0]) == 1
    translations = [text for chat, text in sent if chat == bot['group_id'] and '你好' in text]
    assert translations == ([] if deleted else ['🌐 你好'])
    with closing(engine.database.get_connection()) as db:
        ids = db.execute('SELECT forwarded_id FROM messages WHERE received_id=10 ORDER BY id').fetchall()
    assert len(ids) == (0 if deleted else 2)
    if deleted:
        assert engine.cache.get('ai_language_123') is None


def test_connection_test_requires_both_results_and_never_saves(api, hosted, provider):
    bot, engine, _ = hosted
    path = f"/api/bots/{bot['id']}/ai"
    body = settings(translation=True, moderation=True)
    provider[1].extend([{'score': 99}, {'score': 1, 'language': 'en', 'translation': '有库存吗？'}])
    assert api.post(path + '/test', json=body).status_code == 502
    assert api.post(path + '/test', json=body).status_code == 200
    assert api.get(path).json()['revision'] == 0
    assert engine.message_handler.ai is None


def test_editing_old_message_does_not_change_latest_reply_language(api, hosted, provider, monkeypatch):
    bot, engine, sent = hosted
    api.put(f"/api/bots/{bot['id']}/ai", json=settings(translation=True)).raise_for_status()
    calls, answers = provider
    answers.extend([{'language': 'en', 'translation': '一'}, {'language': 'ja', 'translation': '二'},
                    {'language': 'en', 'translation': '三'}, {'language': 'zh', 'translation': 'はい'}])
    monkeypatch.setattr(engine.bot, 'edit_message_text', lambda **kw: None)
    deliver(api, bot, inbound(10, 'one'))
    deliver(api, bot, inbound(11, 'に'))
    deliver(api, bot, {'update_id': 12, 'edited_message': inbound(10, 'three')['message']})
    deliver(api, bot, group_message(bot, 13, '好的', 456))
    assert 'into ja,' in calls[-1][1]['json']['messages'][0]['content']


def test_saving_ai_settings_does_not_reset_in_flight_limit(api, hosted, provider):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(moderation=True)).raise_for_status()
    slots = engine.message_handler.ai_slots
    with slots, slots:
        api.put(path, json={'config': {'moderation': True, 'threshold': 76}, 'revision': 1}).raise_for_status()
        deliver(api, bot, inbound(15, 'busy'))
        assert not provider[0] and sent == [(bot['group_id'], 'busy')]
    provider[1].append({'score': 80})
    deliver(api, bot, inbound(16, 'promotion'))
    assert len(provider[0]) == 1 and len(sent) == 1
    assert held_reasons(api, bot) == {'promotion': 'AI · 80%'}


@pytest.mark.parametrize('media', [False, True])
def test_translation_overflow_failure_keeps_original_and_topic_mapping(api, hosted, provider, monkeypatch, media):
    bot, engine, _ = hosted
    api.put(f"/api/bots/{bot['id']}/ai", json=settings(translation=True)).raise_for_status()
    provider[1].append({'language': 'en', 'translation': '译' * 5100})
    delivered, fallback = [], []

    def send(chat_id, text=None, caption=None, **kwargs):
        if len(delivered) == 2 and kwargs.get('message_thread_id') == 456:
            raise make_api_error('Too Many Requests', 429)
        delivered.append((kwargs.get('message_thread_id'), text or caption))
        return SimpleNamespace(message_id=700 + len(delivered))

    monkeypatch.setattr(engine.bot, 'send_message', send)
    monkeypatch.setattr(engine.bot, 'send_photo', send)
    monkeypatch.setattr(engine.bot, 'forward_message', lambda *a, **kw: fallback.append(kw))
    update = inbound(21, 'original')
    if media:
        update['message'].pop('text')
        update['message'].update(photo=[dict(file_id='id', file_unique_id='photo', width=10, height=10)],
                                 caption='original')
    deliver(api, bot, update)
    assert not fallback and len(delivered) == 2
    assert delivered[0][1].strip() == 'original' and delivered[1][1].startswith('🌐')
    assert all(topic == 456 for topic, text in delivered)
    with closing(engine.database.get_connection()) as db:
        ids = db.execute('SELECT forwarded_id FROM messages WHERE received_id=21 ORDER BY id').fetchall()
        assert ids == [(701,), (702,)]
    assert engine.cache.get('ai_language_123') == (21, 'en')


@pytest.mark.parametrize('language,translation', [('en', ''), ('und', ''), ('en', 'Hello, do you have this in stock?')])
def test_translation_probe_rejects_no_translation(api, hosted, provider, language, translation):
    bot, _, _sent = hosted
    provider[1].append({'language': language, 'translation': translation})
    response = api.post(f"/api/bots/{bot['id']}/ai/test", json=settings(translation=True))
    assert response.status_code == 502
    assert KEY not in response.text


def test_english_translation_probe_uses_non_english_sample(api, hosted, provider):
    bot, _, _sent = hosted
    provider[1].append({'language': 'zh', 'translation': 'Is this in stock?'})
    response = api.post(f"/api/bots/{bot['id']}/ai/test", json=settings(translation=True, admin_language='en'))
    assert response.status_code == 200
    assert not provider[0][0][1]['json']['messages'][1]['content'].isascii()


def test_excessive_ai_response_is_ignored_and_delivery_continues(api, hosted, provider):
    bot, _, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(moderation=True)).raise_for_status()
    provider[1].append(httpx.Response(200, json={
        'choices': [{'message': {'content': json.dumps({'score': 99})}}],
        'metadata': 'x' * (300 * 1024)}))
    deliver(api, bot, inbound(81, 'first'))
    provider[1].append({'score': 95})
    deliver(api, bot, inbound(82, 'second'))
    assert sent == [(bot['group_id'], 'first')]
    assert held_reasons(api, bot) == {'second': 'AI · 95%'}


def test_deadline_cancels_slow_stream_and_frees_slot(api, hosted, provider, monkeypatch):
    class SlowBody(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            for _ in range(100):
                yield b' '
                await asyncio.sleep(0.01)

        async def aclose(self):
            self.closed = True

    monkeypatch.setattr('platform_app.ai.REQUEST_SECONDS', 0.15)
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    body = settings(moderation=True)
    first, second = SlowBody(), SlowBody()
    provider[1].extend([httpx.Response(200, stream=first), httpx.Response(200, stream=second), {'score': 93}])
    assert api.post(path + '/test', json=body).status_code == 504
    assert first.closed
    api.put(path, json=body).raise_for_status()
    with engine.message_handler.ai_slots:
        deliver(api, bot, inbound(91, 'slow'))
        assert second.closed and sent == [(bot['group_id'], 'slow')]
        deliver(api, bot, inbound(92, 'next'))
    assert len(sent) == 1 and held_reasons(api, bot) == {'next': 'AI · 93%'}


def test_connection_check_does_not_follow_redirects_or_return_provider_secrets(api, hosted, provider):
    bot, _, _sent = hosted
    path = f"/api/bots/{bot['id']}/ai/test"
    provider[1].append(httpx.Response(307, headers={'Location': 'https://other.invalid/'}, text=KEY))
    response = api.post(path, json=settings(moderation=True))
    assert response.status_code == 502 and KEY not in response.text
    assert len(provider[0]) == 1


@pytest.mark.parametrize('broken', ['config', 'key', 'provider'])
def test_unusable_ai_state_keeps_bot_running_and_is_repairable(api, hosted, provider, monkeypatch, broken):
    bot, _, _sent = hosted
    base = f"/api/bots/{bot['id']}"
    path = base + '/ai'
    url = 'https://trusted.example/v1'
    monkeypatch.setenv('AI_BASE_URLS', url)
    api.put(path, json=settings(base_url=url, moderation=True)).raise_for_status()
    api.post(base + '/toggle', json={'enabled': False}).raise_for_status()
    if broken == 'provider':
        monkeypatch.delenv('AI_BASE_URLS')
    else:
        with connection() as db:
            if broken == 'config':
                db.execute('UPDATE bot_ai SET config=? WHERE bot_id=?', ('{invalid', bot['id']))
            else:
                db.execute('UPDATE bot_ai SET encrypted_key=? WHERE bot_id=?', ('invalid', bot['id']))
            db.commit()
    state = api.post(base + '/toggle', json={'enabled': True}).raise_for_status().json()
    assert state['status'] == 'running'
    engine = api.app.state.manager.instances[bot['id']]
    assert engine.message_handler.ai is None
    response = api.get(path).raise_for_status()
    assert response.json()['warning'] and KEY not in response.text
    assert response.json()['revision'] == 1
    config = response.json()['config']
    config.update(moderation=False, translation=False)
    cleared = api.put(path, json={'revision': 1, 'config': config, 'clear_key': True}).raise_for_status().json()
    assert not cleared['has_key'] and not cleared['warning']
    repaired = api.put(path, json={**settings(translation=True), 'revision': 2}).raise_for_status().json()
    assert repaired['has_key'] and not repaired['warning'] and engine.message_handler.ai
    assert not provider[0]


def test_ban_while_waiting_for_model_prevents_delivery(api, hosted, monkeypatch):
    bot, engine, sent = hosted
    base = f"/api/bots/{bot['id']}"
    api.put(base + '/ai', json=settings(moderation=True)).raise_for_status()

    def ban_during_request(*args, **kwargs):
        api.post(base + '/visitors/123/ban').raise_for_status()
        return Prediction(score=1)

    monkeypatch.setattr('platform_app.ai.query', ban_during_request)
    deliver(api, bot, inbound(90, 'visitor text'))
    assert api.get(base + '/visitors?banned=true').json()['total'] == 1
    assert not any(chat == bot['group_id'] for chat, text in sent)
    assert api.get(base + '/stats').json()['incoming_today'] == 0


def test_revoked_permission_blocks_in_flight_edit(api, hosted, monkeypatch):
    bot, engine, _sent = hosted
    base = f"/api/bots/{bot['id']}"
    deliver(api, bot, inbound(41, 'original'))
    api.put(base + '/ai', json=settings(moderation=True)).raise_for_status()
    edits, revoked = [], []

    def revoke(*args, **kwargs):
        response = api.put(base + '/visitors/123/permissions', json={'link': 'deny'})
        revoked.append(response.status_code)
        return Prediction(score=1)

    monkeypatch.setattr('platform_app.ai.query', revoke)
    monkeypatch.setattr(engine.bot, 'edit_message_text', lambda **kw: edits.append(kw))
    deliver(api, bot, {'update_id': 42, 'edited_message': inbound(41, 'https://example.org/')['message']})
    assert revoked == [200] and edits == []


def test_disable_ai_discards_in_flight_translation(api, hosted, monkeypatch):
    bot, engine, sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(translation=True)).raise_for_status()

    def disable(*args, **kwargs):
        api.put(path, json={'revision': 1, 'config': {}, 'clear_key': True}).raise_for_status()
        return Prediction(language='en', translation='旧配置的译文')

    monkeypatch.setattr('platform_app.ai.query', disable)
    deliver(api, bot, inbound(52, 'text'))
    assert engine.message_handler.ai is None
    assert sent == [(bot['group_id'], 'text')]
    assert engine.cache.get('ai_language_123') is None


def test_corrupt_ai_revision_can_be_repaired(api, hosted):
    bot, _, _sent = hosted
    path = f"/api/bots/{bot['id']}/ai"
    api.put(path, json=settings(moderation=True)).raise_for_status()
    with connection() as db:
        db.execute("UPDATE bot_ai SET revision='damaged' WHERE bot_id=?", (bot['id'],))
        db.commit()
    response = api.get(path).raise_for_status().json()
    assert response['revision'] == 0
    cleared = api.put(path, json={'revision': 0, 'config': {}, 'clear_key': True})
    assert cleared.status_code == 200 and not cleared.json()['has_key']

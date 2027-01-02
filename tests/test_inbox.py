"""End-to-end inbox flows with Telegram and provider transports replaced."""
from contextlib import closing
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
from telebot import TeleBot

from tests.test_hosted_telegram import hosted, deliver, group_message
from tests.test_platform_ai import inbound, provider, settings
from tests.test_platform_auth import client
from tests.test_platform_bots_api import api

BASE = '/api/bots/1'
BOX = BASE + '/inbox'


@pytest.fixture
def panel(api, monkeypatch):
    bot = api.post('/api/bots', json={'token':'900001:TEST_TENANT_TOKEN', 'panel_only':True}).raise_for_status().json()
    assert bot['status'] == 'running' and not bot['group_id']
    engine = api.app.state.manager.instances[1]
    sent = []

    def send(chat_id, text, **kwargs):
        assert chat_id > 0
        sent.append((chat_id, text, kwargs))
        return SimpleNamespace(message_id=len(sent))

    monkeypatch.setattr(TeleBot, 'send_message', lambda self, *a, **kw: send(*a, **kw))
    monkeypatch.setattr(TeleBot, 'delete_message', lambda *a, **kw: True)
    monkeypatch.setattr(TeleBot, 'set_message_reaction', lambda *a, **kw: True)
    return bot, engine, sent


def configure(api, **fields):
    config = api.get(BOX+'/settings').raise_for_status().json()
    api.put(BOX+'/settings', json={**config, **fields}).raise_for_status()


def items(api, **query):
    return api.get(BOX+'/messages', params=query).raise_for_status().json()['items']


def review(api, row, action='release', scope=0):
    return api.post(BOX+'/review/'+str(row['id']), json=dict(scope=scope, revision=row['revision'], action=action))


def test_inbox_mark_all_read_keeps_history(api, panel):
    bot, _, sent = panel
    deliver(api, bot, inbound(10, 'first'))
    deliver(api, bot, inbound(11, 'second', 456))
    before = items(api)
    assert api.get(BOX+'?q=absent').json()['pending'] == 2
    assert api.post(BOX+'/read-all', json={'scope': -1}).status_code == 409
    assert api.post(BOX+'/read-all', json={'scope': 0}).json()['marked'] == 2
    assert api.post(BOX+'/read-all', json={'scope': 0}).json()['marked'] == 0
    assert not api.get(BOX+'?pending=true').json()['items']
    assert api.get(BASE+'/stats').json()['pending'] == 0
    assert items(api) == before and not sent
    deliver(api, bot, inbound(12, 'new'))
    assert api.get(BOX).json()['pending'] == 1


def test_banned_contact_excluded_from_pending(api, panel):
    deliver(api, panel[0], inbound(10, 'hello'))
    api.post(BASE+'/visitors/123/ban').raise_for_status()
    assert not api.get(BOX+'?pending=true').json()['items']
    assert not api.get(BOX).json()['items'][0]['pending']
    assert api.get(BASE+'/stats').json()['pending'] == 0
    api.post(BASE+'/visitors/123/unban').raise_for_status()
    assert api.get(BOX+'?pending=true').json()['items'][0]['uid'] == 123
    assert api.get(BASE+'/stats').json()['pending'] == 1


def test_panel_chat_pending_search_restart(api, panel, provider):
    bot, engine, sent = panel
    configure(api, presence='busy', busy='稍等')
    api.put(BASE+'/ai', json=settings(translation=True)).raise_for_status()
    provider[1].extend([{'language':'en','translation':'询价'}, {'language':'en','translation':'还有吗'},
                        {'language':'zh','translation':'in stock'}])
    deliver(api, bot, inbound(10, 'Price 50%'))
    deliver(api, bot, inbound(11, 'available?'))
    assert len(sent) == 1 and sent[0][1] == '稍等'
    assert len(items(api, q='%')) == 1 and items(api, q='询价')[0]['body']=='Price 50%'
    assert api.get(BOX+'?pending=true').json()['items'][0]['uid'] == 123
    assert api.get(BASE+'/visitors').json()['total'] == 1
    assert api.post(BOX+'/reply/124', json={'text':'你好','scope':0}).status_code == 404
    api.post(BOX+'/reply/123', json={'text':'有货','scope':0}).raise_for_status()
    assert sent[-1][:2] == (123, '🌐 in stock')
    assert not api.get(BOX+'?pending=true').json()['items']
    for enabled in [False, True]:
        api.post(BASE+'/toggle', json={'enabled':enabled}).raise_for_status()
    assert items(api)[0]['body']=='有货'
    assert api.get(BASE+'/stats').json()['outgoing_today'] == 1


def test_group_reply_and_edit_release(api, hosted, monkeypatch):
    bot, engine, sent = hosted
    edits = []
    monkeypatch.setattr(engine.bot,'edit_message_text', lambda **kw: edits.append(kw))
    configure(api, first_link=True)
    deliver(api, bot, inbound(10, 'hello'))
    deliver(api, bot, {'update_id':11,'edited_message':inbound(10,'https://example.org/')['message']})
    assert items(api)[0]['body']=='hello'
    assert sent == [(bot['group_id'], 'hello')] and not edits
    row = items(api, kind='hold')[0]
    assert review(api,row,scope=bot['group_id']).status_code == 200
    assert edits and items(api,kind='links')[0]['body']=='https://example.org/'
    deliver(api,bot,group_message(bot,12,'answer',456))
    assert not api.get(BOX+'?pending=true').json()['items']
    assert items(api)[0]['origin']=='group'
    assert api.put(BASE,json={'panel_only':True}).json()['status']=='running'
    assert items(api)==[]
    assert api.put(BASE,json={'group_id':bot['group_id']}).json()['status']=='running'
    assert len(items(api))==2


def test_approved_message_still_translates(api, panel, provider):
    bot, _, _sent = panel
    configure(api, first_link=True)
    api.put(BASE+'/ai', json=settings(translation=True, moderation=True)).raise_for_status()
    deliver(api, bot, inbound(10, 'Is https://example.org yours?'))
    calls, answers = provider
    assert not calls
    answers.append({'language': 'en', 'translation': '这个网站是你们的吗？'})
    review(api, items(api, kind='hold')[0]).raise_for_status()
    assert len(calls) == 1 and items(api)[0]['translation'] == '🌐 这个网站是你们的吗？'
    assert not items(api, kind='hold')


def test_failed_release_stays_in_queue(api, hosted, monkeypatch):
    from tests.helpers import make_api_error

    bot, engine, sent = hosted
    configure(api, first_link=True)
    deliver(api, bot, inbound(10, 'https://example.org'))
    row = items(api, kind='hold')[0]
    api.post(BASE+'/auto-responses', json={'key': 'https://example.org', 'value': '欢迎'}).raise_for_status()
    assert not sent

    def fail(*args, **kwargs):
        raise make_api_error('Unable to deliver to topic', 400)

    with monkeypatch.context() as patch:
        patch.setattr(engine.message_handler, '_send_message_by_type', fail)
        patch.setattr(engine.bot, 'forward_message', lambda *args, **kwargs: pytest.fail('Unexpected fallback'))
        assert review(api, row, scope=bot['group_id']).status_code == 502
    assert not sent and not items(api) and items(api, kind='hold') == [row]
    review(api, row, scope=bot['group_id']).raise_for_status()
    assert [r['origin'] for r in items(api)] == ['auto', 'in'] and not items(api, kind='hold')
    assert sent.count((123, '欢迎')) == 1


def test_moderation_feedback_and_ban(api, panel):
    bot, _, sent = panel
    configure(api, first_link=True, normalize=True, observe_minutes=10, local_ml=True)
    api.post(BASE+'/spam-keywords',json={'keywords':'广告'}).raise_for_status()
    for i, value in enumerate(['https://example.org','广\u200b· 告','刷单兼职日赚千元加微信','你好','@name'],10):
        deliver(api,bot,inbound(i,value))
    rows = items(api,kind='hold')
    assert len(rows)==4 and '朴素贝叶斯' in rows[1]['reason']
    assert rows[0]['reason']=='新访客观察期' and rows[-1]['reason']=='首条外链'
    assert items(api)[0]['body']=='你好'
    review(api,rows[-1]).raise_for_status()
    assert review(api,rows[-1]).status_code==409
    assert len(items(api,kind='links'))==1
    review(api,rows[1],'spam').raise_for_status()
    api.post(BASE+'/visitors/123/ban').raise_for_status()
    assert review(api,rows[0]).status_code==409
    assert api.post(BOX+'/reply/123', json={'text':'hi','scope':0}).status_code==409
    assert not sent


@pytest.mark.parametrize('method',['slider','turnstile'])
def test_web_verification(api,panel,method,monkeypatch):
    bot, engine, sent = panel
    path = '/api/public/verify/'+bot['bot_uid']
    if method=='turnstile':
        monkeypatch.delenv('TURNSTILE_SECRET_KEY', raising=False)
        assert api.put(BASE+'/captcha',json={'methods':[method]}).status_code==422
        monkeypatch.setenv('TURNSTILE_SITE_KEY','site')
        monkeypatch.setenv('TURNSTILE_SECRET_KEY','private')
    api.put(BASE+'/captcha',json={'methods':[method]}).raise_for_status()
    deliver(api,bot,inbound(10,'pending'))
    assert not items(api)
    token = engine.captcha_manager.get_pending(123)['answer']
    assert token in sent[1][2]['reply_markup'].keyboard[0][0].url
    data = {'challenge':token}
    info = api.post(path,json=data).raise_for_status().json()
    assert info['method']==method and 'private' not in str(info)
    if method=='slider':
        assert info['image'].startswith('iVBOR')
        answer = str(engine.cache.get('web_'+token)[1])
    else:
        answer = 'good'
        def check(url,data,timeout):
            assert data['secret']=='private'
            return httpx.Response(200, request=httpx.Request('POST',url),json={'success':True,
                'hostname':urlsplit(api.app.state.manager.settings.public_base_url).hostname,
                'action':'visitor','cdata': token if data['response']=='good' else 'other'})
        monkeypatch.setattr('platform_app.verification.httpx.post',check)
    assert api.post(path,json={**data,'answer':'0'}).status_code==422
    api.post(path,json={**data,'answer':answer}).raise_for_status()
    assert api.post(path,json={**data,'answer':answer}).status_code==410
    assert [m['body'] for m in items(api)]==['pending']


def test_profile_archive_and_scope(api,panel,monkeypatch):
    bot, _, sent = panel
    path = '/api/public/pages/'+bot['bot_uid']
    assert api.get(path).status_code==404
    configure(api,published=True,title='服务',introduction='欢迎',presence='offline')
    assert api.get(path).json()['name']=='服务' and 'busy' not in api.get(path).json()
    deliver(api,bot,inbound(1,'/start'))
    assert '欢迎' in sent[0][1]
    update = inbound(2,'image')
    update['message'].pop('text')
    update['message'].update(photo=[dict(file_id='image',file_unique_id='abc',width=20,height=20)],caption='查看',
                             caption_entities=[dict(type='text_link',offset=0,length=2,url='https://example.org')])
    deliver(api,bot,update)
    photo = items(api,kind='photos')[0]
    assert photo['id']==items(api,kind='links')[0]['id']
    assert items(api)[0]['body']=='现在不在线，已收到你的留言。'
    monkeypatch.setattr(TeleBot,'get_file',lambda *args: SimpleNamespace(file_path='file',file_size=4))
    from unittest.mock import MagicMock
    stream = MagicMock(status_code=200)
    stream.__enter__.return_value = stream
    stream.iter_content.return_value = [b'da', b'ta']
    fetch = MagicMock(return_value=stream)
    monkeypatch.setattr('requests.get', fetch)
    monkeypatch.setattr(TeleBot, 'download_file', lambda *a: pytest.fail('Unbounded download'))
    url = BOX+'/photos/'+str(photo['id'])
    assert api.get(url).content == b'data'
    assert fetch.call_args.args[0].startswith('https://api.telegram.org/file/bot')
    assert fetch.call_args.kwargs['stream'] and not fetch.call_args.kwargs['allow_redirects']
    assert fetch.call_args.kwargs['timeout']
    api.put(BASE, json={'tg_api_url': 'https://telegram.example.org/root'}).raise_for_status()
    assert api.get(url).content == b'data'
    assert fetch.call_args.args[0].startswith('https://telegram.example.org/root/file/bot')
    stream.iter_content.return_value = [b'x' * 65536] * 161
    assert api.get(url).status_code == 413
    api.headers.pop('Authorization')
    assert api.get(url).status_code==401 and api.get(BOX).status_code==401
    assert api.get(path).status_code==200


def test_private_profile_and_reply_photo(api, panel, monkeypatch):
    bot, engine, sent = panel
    deliver(api, bot, inbound(1, 'first'))
    deliver(api, bot, inbound(2, '/profile'))
    url = sent[-1][2]['reply_markup'].keyboard[0][0].url
    token = urlsplit(url).fragment
    path = '/api/public/visitor/' + bot['bot_uid']
    data = dict(challenge=token)
    assert not api.post(path, json=data).json()['nickname']
    data['profile'] = {'nickname': '旅人', 'bio': '喜欢旅行', 'color': 'blue'}
    api.post(path, json=data).raise_for_status()
    assert api.post(path, json=data).status_code == 410
    assert api.get(BOX, params={'q': '旅人'}).json()['items'][0]['bio'] == '喜欢旅行'
    deliver(api, bot, inbound(3, 'second', 456))
    assert not items(api, uid=456)[0]['nickname']
    monkeypatch.setattr(engine.bot, 'send_photo', lambda uid, data: SimpleNamespace(
        photo=[SimpleNamespace(file_id='reply-photo')]))
    path = BOX+'/send-photo/123'
    assert api.post(path, data={'scope':0}, files={'image': b'bad'}).status_code == 422
    api.post(path, data={'scope':0}, files={'image': b'\xff\xd8\xfftest'}).raise_for_status()
    assert items(api,kind='photos')[0]['origin'] == 'panel'
    assert [r['uid'] for r in api.get(BOX+'?pending=true').json()['items']] == [456]


def test_version_check_and_ownership(api, panel, monkeypatch):
    from platform_app.db import connection
    from platform_app.security import create_access_token
    from src import version

    bot, engine, sent = panel
    deliver(api,bot,inbound(1,'private message'))
    with connection() as db:
        other=db.execute("INSERT INTO users(display_name,created_at) VALUES('other',1)").lastrowid
        db.commit()
    headers={'Authorization':'Bearer '+create_access_token(other)}
    for url in [BOX,BOX+'/messages',BOX+'/settings',BOX+'/photos/1']:
        assert api.get(url, headers=headers).status_code==404
    assert api.post(BOX+'/reply/123',json=dict(text='bad',scope=0),headers=headers).status_code==404
    assert api.get('/api/admin/version',headers=headers).status_code==403
    assert not sent
    def latest(url, timeout):
        assert url.endswith('/BetterForward-Platform/commits/' + branch)
        return httpx.Response(200,request=httpx.Request('GET',url),json={'sha':'b'*40})
    monkeypatch.setattr('platform_app.routers.admin.httpx.get',latest)
    for current, branch, same in [
        ('dev', 'main', None), ('beta-bbbbbbb', 'beta', True),
        ('b'*40, 'main', True), ('a'*40, 'main', False),
    ]:
        monkeypatch.setattr(version, 'VERSION', current)
        result = api.get('/api/admin/version').json()
        assert result['branch'] == branch
        assert result['same'] is same


def test_panel_backup_restores_inbox(api,panel,tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from platform_app.main import create_app
    from tests.test_backups import export,restore
    from tests.test_platform_auth import _admin_token

    bot, _, _sent=panel
    configure(api, first_link=True)
    deliver(api,bot,inbound(1,'original'))
    deliver(api,bot,inbound(2,'https://example.org',456))
    blob=export(api)
    monkeypatch.setenv('DATA_DIR', str(tmp_path/'new'))
    with TestClient(create_app()) as target:
        target.headers['Authorization']='Bearer '+_admin_token(target)
        state=restore(target,blob).raise_for_status().json()
        assert state['panel_only'] and state['status']=='running'
        assert items(target)[0]['body']=='original'
        review(target,items(target,kind='hold')[0]).raise_for_status()
        assert items(target,kind='links')[0]['uid']==456


def test_stale_release_and_failed_send(api,panel,monkeypatch):
    bot,engine,sent=panel
    configure(api,first_link=True)
    deliver(api,bot,inbound(1,'https://first.example.org'))
    stale=items(api,kind='hold')[0]
    deliver(api,bot,{'update_id':2,'edited_message':inbound(1,'edited')['message']})
    assert review(api,stale).status_code==409
    review(api,items(api,kind='hold')[0]).raise_for_status()
    assert items(api)[0]['body']=='edited'
    def fail(*args,**kwargs):
        raise RuntimeError('Provider error')
    monkeypatch.setattr(engine.bot,'send_message',fail)
    assert api.post(BOX+'/reply/123',json=dict(text='retry',scope=0)).status_code==502
    assert len(items(api))==1 and api.get(BOX+'?pending=true').json()['items']


def test_verification_locked_after_three_attempts(api,panel):
    bot,engine,_=panel
    api.put(BASE+'/captcha',json={'methods':['slider']}).raise_for_status()
    deliver(api,bot,inbound(1,'blocked'))
    data={'challenge':engine.captcha_manager.get_pending(123)['answer'],'answer':'0'}
    path='/api/public/verify/'+bot['bot_uid']
    assert [api.post(path,json=data).status_code for _ in range(4)]==[422,422,410,410]
    assert not items(api) and not engine.captcha_manager.get_pending(123)


def test_retried_delivery_preserves_edits_and_counts_once(api, hosted):
    bot, engine, sent = hosted
    original = inbound(20, 'before')
    deliver(api, bot, original)
    deliver(api, bot, {'update_id': 21, 'edited_message': inbound(20, 'after')['message']})
    reply = group_message(bot, 22, 'answer', 456)
    deliver(api, bot, reply)
    # Simulate a service restart that has lost the dispatcher's in-memory update IDs.
    dispatcher = api.app.state.manager.dispatcher
    with dispatcher.condition:
        dispatcher.recent.clear()
    deliver(api, bot, original)
    deliver(api, bot, reply)
    assert sent == [(bot['group_id'], 'before'), (123, 'answer')]
    assert [row['body'] for row in items(api)] == ['answer', 'after']
    stats = api.get(BASE+'/stats').json()
    assert stats['incoming_today'] == stats['outgoing_today'] == 1


def test_first_accepted_message_edited_after_a_hold(api, panel):
    bot, _, _sent = panel
    configure(api, first_link=True)
    deliver(api, bot, inbound(1, 'https://example.org'))
    deliver(api, bot, inbound(2, 'hello'))
    deliver(api, bot, {'update_id': 3, 'edited_message': inbound(2, 'https://example.com')['message']})
    assert [row['body'] for row in items(api)] == ['hello']
    assert len(items(api, kind='hold')) == 2


def test_feedback_can_be_corrected_after_release(api, panel):
    from contextlib import closing
    bot, engine, _sent = panel
    configure(api, first_link=True)
    deliver(api, bot, inbound(1, 'https://example.org'))
    review(api, items(api, kind='hold')[0]).raise_for_status()
    accepted = items(api)[0]
    review(api, accepted, 'spam').raise_for_status()
    with closing(engine.database.get_connection()) as db:
        assert db.execute('SELECT message,label FROM desk_feedback').fetchall() == [(accepted['id'], 1)]


def test_hosted_local_first_and_translation_only(api, hosted, provider):
    bot, engine, sent = hosted
    configure(api, local_ml=True, normalize=True, first_link=True)
    ai = BASE + '/ai'
    api.put(ai, json=settings(moderation=True, threshold=90)).raise_for_status()
    calls, answers = provider
    deliver(api, bot, inbound(10, '麻烦帮我查询订单'))
    assert not calls
    assert sent == [(bot['group_id'], '麻烦帮我查询订单')]
    deliver(api, bot, inbound(11, '免费领取红包点击链接加群'))
    assert not calls and len(sent) == 1
    assert '朴素贝叶斯' in items(api, kind='hold')[0]['reason']
    answers.extend([{'score': 94}, {'score': 98}, {'score': 97}])
    deliver(api, bot, inbound(12, '未知'))
    deliver(api, bot, inbound(13, '麻烦帮我查询订单 星空山川银河极光'))
    link = inbound(14, '麻烦帮我查询订单')
    link['message']['entities'] = [dict(type='text_link', offset=0, length=2, url='https://example.org')]
    deliver(api, bot, link)
    assert len(calls) == 3 and len(sent) == 1 and len(items(api, kind='hold')) == 4
    api.put(ai, json={'revision': 1, 'config': {'moderation': True, 'translation': True}}).raise_for_status()
    answers.append({'language': 'en', 'translation': '我的订单在哪'})
    deliver(api, bot, inbound(15, 'where is my order'))
    assert len(calls) == 4 and 'score:' not in calls[-1][1]['json']['messages'][0]['content']
    assert '我的订单在哪' in sent[-1][1]
    deliver(api, bot, inbound(16, '免费领取红包点击链接加群'))
    assert len(calls) == 4 and len(sent) == 2


@pytest.mark.parametrize('anonymous', [False, True])
def test_hosted_group_moderation(api, hosted, monkeypatch, anonymous):
    bot, engine, sent = hosted
    group = bot['group_id']
    def command(n, text, topic=456, sender=None, ref=None):
        update = group_message(bot, n, text, topic)
        if anonymous or sender:
            update['message'].update(sender_chat={'id': sender or group, 'type': 'supergroup'},
                                     **{'from': dict(id=1087968824, first_name='Group', is_bot=True)})
        if ref:
            update['message']['reply_to_message'] = group_message(bot, ref, 'visitor')['message']
        deliver(api, bot, update)

    def blocked():
        with closing(engine.database.get_connection()) as db:
            return db.execute('SELECT user_id FROM blocked_users').fetchall()

    monkeypatch.setattr('src.handlers.command_handler.close_forum_topic', lambda **kw: True)
    monkeypatch.setattr('src.handlers.command_handler.reopen_forum_topic', lambda **kw: True)
    if anonymous:
        monkeypatch.setattr(engine.bot, 'get_chat_member', lambda *a: SimpleNamespace(status='member'))
    deliver(api, bot, inbound(10, 'before'))
    command(11, '/ban')
    assert blocked() == [(123,)] and '123' in sent[-1][1]
    count = len(sent)
    deliver(api, bot, inbound(12, 'blocked'))
    assert not any(chat == group for chat, _ in sent[count:])
    command(13, '/unban')
    assert not blocked()
    command(14, '/ban 222')
    assert not blocked() and '不一致' in sent[-1][1]
    command(15, '/ban@other_bot')
    command(16, '/ban', sender=-9090)
    assert not blocked()
    command(17, '/ban', None, ref=101)
    assert blocked() == [(123,)]
    command(18, '/unban 123', None)
    assert not blocked()
    command(19, '/ban', None)
    assert '访客 ID' in sent[-1][1]
    command(20, '/ban@forward_test_bot 222', None)
    assert blocked() == [(222,)]
    monkeypatch.setattr(engine.bot, 'get_chat_member', lambda *a: SimpleNamespace(status='member'))
    deliver(api, bot, group_message(bot, 21, '/ban', 456))
    assert blocked() == [(222,)] and '管理员' in sent[-1][1]


def test_missing_spam_topic_never_posts_to_general(api, hosted):
    bot, engine, sent = hosted
    configure(api, first_link=True)
    engine.cache.delete('spam_topic_id')
    deliver(api, bot, inbound(1, 'https://example.org'))
    assert not sent and len(items(api, kind='hold')) == 1


def test_unavailable_topic_keeps_private_message_out_of_general(api, hosted, monkeypatch):
    from tests.helpers import make_api_error

    bot, engine, sent = hosted
    def fail(*args, **kwargs):
        raise make_api_error('Bad Request: topic closed', 400)

    monkeypatch.setattr(engine.message_handler, '_send_message_by_type', fail)
    monkeypatch.setattr(engine.bot, 'forward_message', lambda *args, **kwargs: sent.append('general'))
    deliver(api, bot, inbound(1, 'hello'))
    assert not sent and items(api)[0]['body'] == 'hello'
    assert '未能同步' in items(api)[0]['reason']
    api.post(BOX+'/reply/123', json={'text':'received', 'scope':bot['group_id']}).raise_for_status()
    assert sent == [(123, 'received')]
    assert not api.get(BOX+'?pending=true').json()['items']


def test_missing_group_topic_keeps_inbox_and_allows_review(api, hosted, monkeypatch):
    bot, engine, _sent = hosted
    monkeypatch.setattr(engine.message_handler, '_get_or_create_thread', lambda *a: None)
    configure(api, first_link=True)
    deliver(api, bot, inbound(1, 'hello'))
    assert items(api)[0]['body'] == 'hello'
    assert api.get(BOX+'?pending=true').json()['items'][0]['uid'] == 123
    deliver(api, bot, {'update_id': 2, 'edited_message': inbound(1, 'updated')['message']})
    assert items(api)[0]['body'] == 'updated'
    deliver(api, bot, {'update_id': 3, 'edited_message': inbound(1, 'https://example.org')['message']})
    review(api, items(api, kind='hold')[0], scope=bot['group_id']).raise_for_status()
    assert not items(api, kind='hold') and items(api)[0]['body'] == 'https://example.org'
    assert api.get(BASE+'/stats').json()['incoming_today'] == 1


def test_web_challenge_expires_when_message_buffer_is_lost(api, panel):
    bot, engine, _sent = panel
    api.put(BASE+'/captcha', json={'methods':['slider']}).raise_for_status()
    deliver(api, bot, inbound(1, 'first'))
    token = engine.captcha_manager.get_pending(123)['answer']
    for enabled in [False, True]:
        api.post(BASE+'/toggle', json={'enabled': enabled}).raise_for_status()
    path = '/api/public/verify/'+bot['bot_uid']
    assert api.post(path, json={'challenge':token}).status_code == 410
    deliver(api, bot, inbound(2, 'again'))
    new = api.app.state.manager.instances[1]
    current = new.captcha_manager.get_pending(123)['answer']
    assert current != token
    data = {'challenge':current, 'answer':str(new.cache.get('web_'+current)[1])}
    api.post(path, json=data).raise_for_status()
    assert [row['body'] for row in items(api)] == ['again']


def test_paused_bot_upgraded_before_next_start(api, panel):
    from contextlib import closing
    bot, engine, _sent = panel
    api.post(BASE+'/toggle', json={'enabled': False}).raise_for_status()
    with closing(engine.database.get_connection()) as db:
        db.executescript('DROP TABLE desk_settings; DROP TABLE desk_messages;')
    manager = api.app.state.manager
    manager.restore()
    assert not manager.instances and manager.row(bot['id'])['status'] == 'stopped'
    assert api.get(BOX).raise_for_status().json()['items'] == []
    assert api.get(BOX+'/settings').raise_for_status().json()['presence'] == 'online'


def test_reception_updates_merge_and_detect_conflicts(api, panel):
    path = BOX + '/settings'
    old = api.get(path).raise_for_status().json()
    configure(api, first_link=True, published=True, title='新标题')
    api.put(path, json={'presence': 'offline'}).raise_for_status()
    saved = api.get(path).json()
    assert saved['published'] and saved['first_link'] and saved['title'] == '新标题'
    merged = api.put(path, json={**old, 'expected': old, 'busy': '稍候'}).raise_for_status().json()
    assert merged == {**saved, 'busy': '稍候'}
    conflict = api.put(path, json={**old, 'expected': old, 'title': '旧页面', 'normalize': True})
    assert conflict.status_code == 409
    assert api.get(path).json() == merged
    assert panel[1].message_handler.inbox.config.model_dump() == merged


def test_only_latest_profile_link_can_save(api, panel):
    bot, _, sent = panel
    deliver(api, bot, inbound(1, 'hello'))
    path = '/api/public/visitor/' + bot['bot_uid']

    def issue_link(number):
        deliver(api, bot, inbound(number, '/profile'))
        return urlsplit(sent[-1][2]['reply_markup'].keyboard[0][0].url).fragment

    older = issue_link(2)
    newer = issue_link(3)
    assert api.post(path, json={'challenge':older}).status_code == 410
    api.post(path, json={'challenge':newer, 'profile':{'nickname':'new'}}).raise_for_status()
    assert api.post(path, json={'challenge':older, 'profile':{'nickname':'old'}}).status_code == 410
    assert items(api)[0]['nickname'] == 'new'


def test_retried_template_does_not_send_twice(api, hosted):
    bot, _, sent = hosted
    api.post(BASE+'/templates', json={'content':'答复'}).raise_for_status()
    deliver(api, bot, inbound(1, 'hello'))
    command = group_message(bot, 2, '/r 1', 456)
    deliver(api, bot, command)
    deliver(api, bot, {**command, 'update_id':3})
    assert sent.count((123, '答复')) == 1
    assert [entry['origin'] for entry in items(api)] == ['template', 'in']
    assert api.get(BASE+'/stats').json()['outgoing_today'] == 1


def test_upgrade_keeps_previous_pending_state(api, panel):
    from contextlib import closing

    bot, engine, _sent = panel
    deliver(api, bot, inbound(1, 'answered'))
    api.post(BOX+'/reply/123', json={'scope':0, 'text':'reply'}).raise_for_status()
    deliver(api, bot, inbound(2, 'unanswered', 456))
    api.post(BASE+'/toggle', json={'enabled':False}).raise_for_status()
    with closing(engine.database.get_connection()) as db:
        db.execute('ALTER TABLE desk_messages DROP COLUMN replied_through')
        db.commit()
    api.post(BASE+'/toggle', json={'enabled':True}).raise_for_status()
    assert [r['uid'] for r in api.get(BOX+'?pending=true').raise_for_status().json()['items']] == [456]
    assert len(items(api)) == 3
    deliver(api, bot, inbound(3, 'another question'))
    assert {r['uid'] for r in api.get(BOX+'?pending=true').json()['items']} == {123, 456}


def test_photo_reply_covers_only_the_selected_conversation(api, panel, monkeypatch):
    bot, engine, _sent = panel
    deliver(api, bot, inbound(1, 'original'))
    seen = items(api)[0]['id']
    deliver(api, bot, inbound(2, 'new message'))
    latest = items(api)[0]['id']
    sent = []

    def photo(uid, data):
        sent.append(uid)
        return SimpleNamespace(photo=[SimpleNamespace(file_id='uploaded')])

    monkeypatch.setattr(engine.bot, 'send_photo', photo)
    files = {'image': bytes.fromhex('ffd8ff') + b'test'}
    path = BOX+'/send-photo/123'
    for through, pending in [(seen, True), (latest, False)]:
        api.post(path, data={'scope':0, 'through':through}, files=files).raise_for_status()
        assert bool(api.get(BOX+'?pending=true').json()['items']) == pending
    assert api.post(path, data={'scope':0, 'through':latest + 100}, files=files).status_code == 409
    assert sent == [123, 123]


def test_panel_reply_does_not_clear_unseen_messages(api, panel):
    bot, _, sent = panel
    deliver(api, bot, inbound(1, 'question'))
    seen = items(api)[0]['id']
    deliver(api, bot, inbound(2, 'follow-up'))
    deliver(api, bot, inbound(3, 'other visitor', 456))
    other = items(api)[0]['id']
    path = BOX+'/reply/123'
    api.post(path, json={'scope':0, 'text':'first answer', 'through':seen}).raise_for_status()
    assert {r['uid'] for r in api.get(BOX+'?pending=true').json()['items']} == {123, 456}
    assert api.post(path, json={'scope':0, 'text':'wrong', 'through':other}).status_code == 409
    assert len(sent) == 1
    api.post(path, json={'scope':0, 'text':'second answer'}).raise_for_status()
    assert [r['uid'] for r in api.get(BOX+'?pending=true').json()['items']] == [456]


@pytest.mark.parametrize('source', ['panel', 'group', 'template'])
def test_arrival_while_sending_remains_pending(api, hosted, monkeypatch, source):
    from telebot import types
    bot, engine, _sent = hosted
    deliver(api, bot, inbound(1, 'original'))
    original_send = engine.bot.send_message

    def send(chat_id, text, **kwargs):
        if chat_id == 123:
            engine.process_update(types.Update.de_json(inbound(3, 'new question')))
        return original_send(chat_id, text, **kwargs)

    monkeypatch.setattr(engine.bot, 'send_message', send)
    if source == 'panel':
        api.post(BOX+'/reply/123', json={'text':'answer', 'scope':bot['group_id']}).raise_for_status()
    else:
        api.post(BASE+'/templates', json={'content':'answer'}).raise_for_status()
        deliver(api, bot, group_message(bot, 2, '/r 1' if source == 'template' else 'answer', 456))
    assert [r['body'] for r in items(api)] == ['answer', 'new question', 'original']
    assert api.get(BOX+'?pending=true').json()['items']
    monkeypatch.setattr(engine.bot, 'send_message', original_send)
    deliver(api, bot, group_message(bot, 4, 'next answer', 456))
    assert not api.get(BOX+'?pending=true').json()['items']
    assert api.get(BOX).json()['pending'] == 0
    assert api.get(BASE+'/stats').json()['pending'] == 0
    assert items(api)[0]['body'] == 'next answer'


@pytest.mark.parametrize('change', ['ban', 'switch'])
def test_panel_translation_rechecks_destination(api, panel, monkeypatch, change):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from platform_app.ai import Prediction

    bot, _, sent = panel
    deliver(api, bot, inbound(1, 'question'))
    api.put(BASE+'/ai', json=settings(translation=True, visitor_language='en')).raise_for_status()
    started, resume = Event(), Event()

    def translate(*args, **kwargs):
        started.set()
        assert resume.wait(6)
        return Prediction(language='zh', translation='answer')

    monkeypatch.setattr('platform_app.ai.query', translate)
    if change == 'switch':
        monkeypatch.setattr(TeleBot, 'send_message', lambda *args, **kwargs: SimpleNamespace(message_id=10))
        monkeypatch.setattr(panel[1].bot, 'send_message', lambda *args, **kwargs: pytest.fail('Stale send'))
    with ThreadPoolExecutor(2) as pool:
        result = pool.submit(api.post, BOX+'/reply/123', json={'scope':0, 'text':'答复'})
        try:
            assert started.wait(3)
            if change == 'ban':
                update = pool.submit(api.post, BASE+'/visitors/123/ban')
            else:
                update = pool.submit(api.put, BASE, json={'group_id':-100123})
            response = update.result(timeout=2).raise_for_status()
            if change == 'switch':
                assert response.json()['status'] == 'running'
        finally:
            resume.set()
        assert result.result(timeout=3).status_code == 409
    assert not any(chat == 123 for chat, _, _ in sent)


def test_slow_turnstile_allows_ban_and_rechecks_it(api, panel, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    bot, engine, _sent = panel
    monkeypatch.setenv('TURNSTILE_SITE_KEY', 'site')
    monkeypatch.setenv('TURNSTILE_SECRET_KEY', 'test-only')
    api.put(BASE+'/captcha', json={'methods':['turnstile']}).raise_for_status()
    deliver(api, bot, inbound(1, 'waiting'))
    token = engine.captcha_manager.get_pending(123)['answer']
    started, resume = Event(), Event()

    def check(*args):
        started.set()
        assert resume.wait(6)
        return True

    monkeypatch.setattr('platform_app.verification.verify_turnstile', check)
    path = '/api/public/verify/' + bot['bot_uid']
    with ThreadPoolExecutor(2) as pool:
        result = pool.submit(api.post, path, json={'challenge':token, 'answer':'ok'})
        try:
            assert started.wait(3)
            pool.submit(api.post, BASE+'/visitors/123/ban').result(timeout=2).raise_for_status()
        finally:
            resume.set()
        assert result.result(timeout=3).status_code == 410
    assert not items(api)


def test_dashboard_stats_follow_current_inbox(api, panel):
    bot, _, _ = panel
    configure(api, presence='busy', first_link=True)
    deliver(api, bot, inbound(10, 'https://example.org'))
    stats = api.get('/api/bots').raise_for_status().json()[0]['stats']
    assert stats['presence'] == 'busy'
    assert stats['blocked_today'] == stats['daily'][-1]['blocked'] == 1
    assert stats['pending'] == 0
    review(api, items(api, kind='hold')[0]).raise_for_status()
    deliver(api, bot, inbound(11, 'hello'))
    stats = api.get(BASE+'/stats').raise_for_status().json()
    assert stats['pending'] == 1 and stats['blocked_today'] == 0
    api.post(BOX+'/reply/123', json={'text':'有货','scope':0}).raise_for_status()
    assert api.get(BASE+'/stats').json()['pending'] == 0

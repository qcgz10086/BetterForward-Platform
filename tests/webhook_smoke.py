"""Run from the repository root with python -m tests.webhook_smoke after building web/."""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing, contextmanager
from itertools import count
import logging
import math
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import tempfile
from threading import Thread
from time import monotonic, perf_counter_ns, sleep
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
import uvicorn
from telebot import TeleBot, apihelper


class LocalTelegram:
    """Accept only simulated Telegram calls. Remember what would have been delivered."""

    def __init__(self):
        self.targets = {}
        self.sent = defaultdict(list)
        self.ids = count(10000)

    def request(self, token, method_name, method='get', params=None, files=None):
        uid = int(token.split(':')[0])
        if method_name == 'getMe':
            return dict(id=uid, is_bot=True, first_name='Test', username=f'test{uid}_bot', can_join_groups=True,
                        can_read_all_group_messages=True, supports_guest_queries=False, supports_inline_queries=False,
                        can_connect_to_business=False, has_main_web_app=False, has_topics_enabled=False,
                        allows_users_to_create_topics=False, has_topic_sidebar=False, can_manage_bots=False,
                        supports_join_request_queries=False, needs_inline_query_location=False)
        if method_name == 'setWebhook':
            self.targets[uid] = urlsplit(params['url']).path, params['secret_token']
            return True
        if method_name == 'createForumTopic':
            return {'message_thread_id': 99 if 'Spam' in params['name'] else uid + 100}
        if method_name == 'sendMessage':
            from src.config import get_current_language

            chat, text = int(params['chat_id']), params['text']
            thread = params.get('message_thread_id')
            if text.startswith(('incoming-', 'reply-')):
                self.sent[uid].append((chat, thread, text, get_current_language()))
            return {'message_id': next(self.ids), 'date': 1, 'text': text,
                    'chat': {'id': chat, 'type': 'private' if chat > 0 else 'supergroup'}}
        if method_name in ('setMyCommands', 'pinChatMessage', 'setMessageReaction'):
            return True
        raise AssertionError(f'Unexpected Telegram method {method_name}')


class TimedApp:
    def __init__(self, app):
        self.app = app
        self.samples = []

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope['path'].startswith('/webhook/'):
            return await self.app(scope, receive, send)
        start = perf_counter_ns()
        received = headers = None

        async def read():
            nonlocal received
            message = await receive()
            if message['type'] == 'http.request' and not message.get('more_body'):
                received = perf_counter_ns()
            return message

        async def write(message):
            nonlocal headers
            if message['type'] == 'http.response.start':
                headers = perf_counter_ns()
            await send(message)
            if message['type'] == 'http.response.body' and not message.get('more_body'):
                end = perf_counter_ns()
                if received is None or headers is None:
                    raise AssertionError('Webhook returned before reading the full request or starting the response')
                self.samples.append((end - start, headers - received, received - start, end - headers))

        await self.app(scope, read, write)


@contextmanager
def serve(app):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level='warning'))
        thread = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 30
            while not server.started:
                if not thread.is_alive() or monotonic() > deadline:
                    raise RuntimeError('Uvicorn startup failed')
                sleep(0.01)
            yield 'http://127.0.0.1:' + str(sock.getsockname()[1])
        finally:
            server.should_exit = True
            thread.join(30)
            assert not thread.is_alive(), 'Uvicorn shutdown timed out'


def drive(base, targets, clients, messages, reply=False):
    """Send each conversation on one connection, with the HTTP clients in a separate process."""
    logging.getLogger('httpx').setLevel(logging.WARNING)

    def lane(assigned):
        durations = []
        with httpx.Client(base_url=base, trust_env=False, timeout=30) as client:
            numbers = [messages + 1] if reply else range(1, messages + 1)
            for n in numbers:
                for uid, (path, secret) in assigned:
                    chat = -uid if reply else uid + 1
                    message = {'message_id': n, 'date': 1, 'text': f'reply-{uid}' if reply else f'incoming-{uid}-{n}',
                               'chat': {'id': chat, 'type': 'supergroup' if reply else 'private'},
                               'from': {'id': 42 if reply else chat, 'is_bot': False, 'first_name': 'Test'}}
                    if reply:
                        message.update(message_thread_id=uid + 100, is_topic_message=True)
                    for _ in range(2 if n % 4 == 0 and not reply else 1):
                        start = perf_counter_ns()
                        response = client.post(path, headers={'X-Telegram-Bot-Api-Secret-Token': secret},
                                               json={'update_id': n, 'message': message})
                        durations.append(perf_counter_ns() - start)
                        assert response.status_code == 200 and response.json() == {'ok': True}
        return durations

    lanes = [list(targets.items())[i::clients] for i in range(clients)]
    with ThreadPoolExecutor(max_workers=clients) as pool:
        return [value for batch in pool.map(lane, lanes) for value in batch]


def report(name, samples):
    ordered = sorted(samples)
    slow = sum(ns > 10_000_000 for ns in ordered)
    print(f'{name} n={len(ordered)} p95={ordered[math.ceil(len(ordered) * .95) - 1] / 1e6:.3f}ms '
          f'max={ordered[-1] / 1e6:.3f}ms over10ms={slow}', flush=True)
    return slow


def check_web(client, password):
    assert client.get('/api/auth/public-config').raise_for_status().json()['registration_mode'] == 'invite_only'
    login = client.post('/api/auth/login', json={'username': 'operator', 'password': password})
    client.headers['Authorization'] = 'Bearer ' + login.raise_for_status().json()['access_token']
    html = client.get('/').raise_for_status().text
    assert '<div id="app">' in html and client.get('/bots/new').raise_for_status().text == html
    assets = re.findall(r'(?:src|href)="(/assets/[^" ]+)"', html)
    assert assets
    for asset in assets:
        response = client.get(asset).raise_for_status()
        assert response.content and 'text/html' not in response.headers['content-type']
    print(f'Login, public config, SPA and {len(assets)} assets OK', flush=True)


def run(args):
    # Load the legacy CLI parser only after the smoke tool has processed --help.
    from platform_app.main import create_app

    logging.getLogger().setLevel(logging.WARNING)
    transport = LocalTelegram()
    timed = TimedApp(create_app())
    password = secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory(prefix='bf-smoke-') as path:
        env = dict(DATA_DIR=path, MASTER_ENCRYPTION_KEY=secrets.token_hex(32), JWT_SECRET_KEY=secrets.token_hex(32),
                   MASTER_BOT_TOKEN='', ADMIN_INIT_USERNAME='operator', ADMIN_INIT_PASSWORD=password,
                   PUBLIC_BASE_URL='https://example.invalid', DEFAULT_REGISTRATION_MODE='invite_only',
                   DISPATCHER_WORKERS=str(args.workers))
        with (patch.dict(os.environ, env), patch.object(apihelper, '_make_request', transport.request),
              patch.object(TeleBot, 'get_chat', lambda _, chat: SimpleNamespace(id=chat, title='Test', is_forum=True)),
              patch.object(TeleBot, 'get_chat_member', lambda *_: SimpleNamespace(can_manage_topics=True,
                                                                                 can_delete_messages=True)),
              serve(timed) as base, httpx.Client(base_url=base, trust_env=False, timeout=30) as client):
            check_web(client, password)
            bots = []
            for i in range(args.bots):
                uid = 900000 + i
                payload = dict(token=f'{uid}:TEST_ONLY', language=('zh_CN', 'ja_JP', 'en_US')[i % 3], group_id=-uid)
                bot = client.post('/api/bots', json=payload).raise_for_status().json()
                assert bot['status'] == 'running', bot['status_message']
                assert transport.targets[uid][0] == '/webhook/' + bot['bot_uid']
                bots.append(bot)
            dispatcher = timed.app.state.manager.dispatcher
            assert len(dispatcher.workers) == args.workers
            durations = []
            drain = []
            with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context('spawn')) as pool:
                for reply in (False, True):
                    future = pool.submit(drive, base, transport.targets, args.clients, args.messages, reply)
                    durations.extend(future.result(timeout=120))
                    started = monotonic()
                    with dispatcher.condition:
                        assert dispatcher.condition.wait_for(lambda: not dispatcher.queues, timeout=60)
                    drain.append(monotonic() - started)
            for bot in bots:
                uid, lang = bot['tg_bot_id'], bot['language']
                expected = [(-uid, uid + 100, f'incoming-{uid}-{n}', lang) for n in range(1, args.messages + 1)]
                expected.append((uid + 1, None, f'reply-{uid}', lang))
                assert transport.sent[uid] == expected, f'Incorrect delivery for bot {uid}'
                with closing(sqlite3.connect(timed.app.state.manager.storage_path(bot['id']))) as conn:
                    assert conn.execute('PRAGMA quick_check').fetchone() == ('ok',)
                    mappings = conn.execute('SELECT received_id,topic_id,in_group FROM messages ORDER BY id').fetchall()
                    assert mappings == [(n, uid + 100, int(n > args.messages)) for n in range(1, args.messages + 2)]
                    journal = conn.execute('SELECT scope,uid,origin,body FROM desk_messages ORDER BY id').fetchall()
                    assert journal == [(-uid, uid + 1, 'in' if thread else 'group', text)
                                       for _, thread, text, _ in expected]
                    stats = conn.execute('SELECT SUM(incoming),SUM(outgoing) FROM daily_stats').fetchone()
                    assert stats == (args.messages, 1)
            assert len(timed.samples) == len(durations) == args.bots * (args.messages + args.messages // 4 + 1)
        assert not any(worker.is_alive() for worker in dispatcher.workers)
    assert not Path(path).exists()
    print(f'{args.bots} bots, {args.clients} clients, {args.workers} workers, {args.messages} messages per bot, '
          'delivery, retries, language, mappings, inbox, stats and cleanup OK')
    print(f'Queue drain after HTTP responses: incoming={drain[0]:.3f}s replies={drain[1]:.3f}s')
    service, handling, _, _ = zip(*timed.samples)
    _, core, receive, send = max(timed.samples)
    print(f'Slowest ASGI response in ms: before body={receive / 1e6:.3f} '
          f'handling={core / 1e6:.3f} sending={send / 1e6:.3f}')
    report('Round trip', durations)
    report('Body to response start', handling)
    return report('Full ASGI response', service)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O to enable delivery checks')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bots', type=int, default=50)
    parser.add_argument('--clients', type=int, default=4)
    parser.add_argument('--workers', type=int, default=12, help='Shared dispatcher threads')
    parser.add_argument('--messages', type=int, default=20)
    parser.add_argument('--strict', action='store_true', help='Fail if any ASGI response exceeds 10 ms')
    args = parser.parse_args()
    if not 1 <= args.clients <= args.bots or args.messages < 1 or args.workers < 1:
        parser.error('Use positive counts, with at least one bot per client')
    slow = run(args)
    if args.strict and slow:
        raise SystemExit(1)

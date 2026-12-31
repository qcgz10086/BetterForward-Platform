"""Hosted message journal. The active Telegram group scopes conversations and review decisions."""
from contextlib import closing
import html
import json
import logging
import sqlite3
import secrets
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from telebot import types
from src.utils.helpers import is_user_blocked

from platform_app import filtering

logger = logging.getLogger(__name__)


LATEST_CONVERSATIONS = """SELECT uid,max(id) last_id,NOT EXISTS (SELECT 1 FROM blocked_users WHERE user_id=desk_messages.uid)
                AND max(CASE WHEN origin='in' THEN id ELSE 0 END) >
                max(CASE WHEN origin IN ('panel','group','template') THEN coalesce(replied_through,id)
                         WHEN origin='in' THEN coalesce(replied_through,0) ELSE 0 END) pending
            FROM desk_messages WHERE scope=? AND origin!='hold' GROUP BY uid"""


class Preferences(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    first_link: bool = False
    normalize: bool = False
    local_ml: bool = False
    ml_threshold: int = Field(95, ge=50, le=100)
    observe_minutes: int = Field(0, ge=0, le=10080)
    presence: Literal['online', 'busy', 'offline'] = 'online'
    busy: str = Field('正在处理其他消息，稍后回复你。', min_length=1, max_length=1024)
    offline: str = Field('现在不在线，已收到你的留言。', min_length=1, max_length=1024)
    cooldown: int = Field(30, ge=1, le=1440)
    published: bool = False
    title: str = Field('', max_length=60)
    introduction: str = Field('', max_length=1000)
    hours: str = Field('', max_length=100)
    button: str = Field('发起私聊', min_length=1, max_length=30)
    color: Literal['teal', 'blue', 'violet', 'rose'] = 'teal'


def initialize_inbox(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=30)) as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS desk_settings (id INTEGER PRIMARY KEY, config TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS desk_people (
            scope INTEGER, uid INTEGER, name TEXT, username TEXT, first_mid INTEGER,
            PRIMARY KEY(scope,uid));
        CREATE TABLE IF NOT EXISTS desk_profiles (
            scope INTEGER, uid INTEGER, nickname TEXT, bio TEXT, color TEXT,
            PRIMARY KEY(scope,uid));
        CREATE TABLE IF NOT EXISTS desk_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, scope INTEGER NOT NULL, uid INTEGER NOT NULL,
            origin TEXT NOT NULL, mid INTEGER, kind TEXT NOT NULL, body TEXT NOT NULL,
            translation TEXT, links TEXT NOT NULL, file_id TEXT, created INTEGER NOT NULL,
            edited INTEGER, reason TEXT, raw TEXT, revision INTEGER DEFAULT 1,
            UNIQUE(scope,uid,origin,mid));
        CREATE INDEX IF NOT EXISTS desk_dialog ON desk_messages(scope,uid,id);
        CREATE INDEX IF NOT EXISTS desk_kind ON desk_messages(scope,origin,id);
        CREATE TABLE IF NOT EXISTS desk_feedback (
            id INTEGER PRIMARY KEY, scope INTEGER, message INTEGER UNIQUE, label INTEGER, body TEXT);
        ''')
        if 'replied_through' not in {r[1] for r in db.execute('PRAGMA table_info(desk_messages)')}:
            db.execute('ALTER TABLE desk_messages ADD COLUMN replied_through INTEGER')


def preferences(db):
    row = db.execute('SELECT config FROM desk_settings WHERE id=1').fetchone()
    return Preferences.model_validate_json(row[0]) if row else Preferences()


def save_event(db, scope, uid, origin, body, *, message=None, translation=None, reason=None,
               kind='text', file_id=None, mid=None, through=None):
    raw = None
    urls = [] if message else list(dict.fromkeys(filtering.LINK.findall(body)))
    if message:
        mid = message.message_id
        kind = message.content_type
        urls = filtering.links(message)
        if message.photo:
            file_id = message.photo[-1].file_id
        elif kind in ('voice', 'audio', 'video', 'sticker', 'animation', 'document'):
            file_id = getattr(message, kind).file_id
        if origin == 'hold':
            data = {key: value for key, value in message.json.items() if key in (
                'message_id', 'date', 'chat', 'from', 'text', 'entities', 'caption', 'caption_entities',
                'media_group_id', 'contact', 'photo', 'audio', 'video', 'voice', 'document', 'animation', 'sticker')}
            raw = json.dumps(data, ensure_ascii=False)
    db.execute('''INSERT INTO desk_messages(scope,uid,origin,mid,kind,body,translation,links,file_id,created,reason,raw,replied_through)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,uid,origin,mid) DO UPDATE SET
                  kind=excluded.kind,body=excluded.body,translation=excluded.translation,links=excluded.links,
                  file_id=excluded.file_id,edited=excluded.created,reason=excluded.reason,raw=excluded.raw,
                  revision=revision+1''',
               (scope, uid, origin, mid, kind, body, translation, json.dumps(urls, ensure_ascii=False),
                file_id, int(time.time()), reason, raw, through))


class Inbox:
    def __init__(self, engine, row, base):
        self.engine = engine
        self.scope = row['group_id'] or 0
        self.base = base
        self.uid = row['bot_uid']
        with closing(sqlite3.connect(engine.db_path)) as db:
            self.config = preferences(db)

    def latest_incoming(self, db, uid):
        return db.execute("SELECT coalesce(max(id),0) FROM desk_messages WHERE scope=? AND uid=? AND origin='in'",
                          (self.scope, uid)).fetchone()[0]

    def template(self, cursor, uid, body, mid, through):
        save_event(cursor, self.scope, uid, 'template', body, mid=mid, through=through)

    def has_original(self, db, message, accepted=False):
        return db.execute('SELECT 1 FROM desk_messages WHERE scope=? AND uid=? AND mid=? '
                          'AND origin IN (?,?)', (self.scope, message.chat.id, message.message_id,
                                                 'in', 'in' if accepted else 'hold')).fetchone()

    def has_group_reply(self, db, uid, mid):
        return db.execute("SELECT 1 FROM desk_messages WHERE scope=? AND uid=? AND origin IN ('group','template') AND mid=?",
                          (self.scope, uid, mid)).fetchone()

    def challenge(self, uid, method):
        from platform_app.verification import issue
        issue(self.engine, self.base, self.uid, uid, method)

    def personal_page(self, message):
        uid = message.chat.id
        if uid != message.from_user.id:
            return
        with closing(sqlite3.connect(self.engine.db_path)) as db:
            if is_user_blocked(db, uid):
                return
            if not db.execute("SELECT 1 FROM desk_messages WHERE scope=? AND uid=? AND origin='in'",
                              (self.scope, uid)).fetchone():
                self.engine.bot.send_message(uid, '请先发送一条普通私信，再打开个人主页。')
                return
        token = secrets.token_urlsafe(32)
        cache = self.engine.cache
        with self.engine.captcha_manager.user_lock(uid):
            previous = cache.get(f'profile_current_{uid}')
            if previous:
                cache.delete('profile_' + previous)
            cache.set('profile_' + token, (uid, self.scope), expire=300)
            cache.set(f'profile_current_{uid}', token, expire=300)
        url = f'{self.base}/visitor/{self.uid}#{token}'
        button = types.InlineKeyboardButton('编辑个人主页', url=url)
        self.engine.bot.send_message(uid, '请使用最新链接，5 分钟内有效。仅供本人使用，请勿转发。',
                                     reply_markup=types.InlineKeyboardMarkup().add(button))

    def greeting(self, chat):
        config = self.config
        if not config.published:
            return False
        button = types.InlineKeyboardButton('查看主页', url=f'{self.base}/p/{self.uid}')
        text = '\n\n'.join(filter(None, (config.title, config.introduction, config.hours)))
        self.engine.bot.send_message(chat, text or '欢迎留言', reply_markup=types.InlineKeyboardMarkup().add(button))
        return True

    def detect(self, cursor, message):
        return filtering.detect(cursor, self.scope, message, self.config, self.engine.keyword_detector)

    def record(self, cursor, message, uid, origin, translation=None, spam=None, reason=None, through=None):
        if origin in ('in', 'hold'):
            user = message.from_user
            name = ' '.join(filter(None, [user.first_name, user.last_name]))
            cursor.execute('''INSERT INTO desk_people(scope,uid,name,username,first_mid)
                VALUES(?,?,?,?,CASE WHEN NOT EXISTS(SELECT 1 FROM user_stats WHERE user_id=?) THEN ? END)
                ON CONFLICT(scope,uid) DO UPDATE SET name=excluded.name,username=excluded.username,
                first_mid=coalesce(excluded.first_mid, desk_people.first_mid)''',
                (self.scope, uid, name, user.username, uid, message.message_id if origin == 'in' else None))
        if spam is not None:
            reason = spam.get('detector', '广告')
            if 'confidence' in spam:
                reason += f" · {spam['confidence']:.0%}"
            if spam.get('matched'):
                reason += ' · ' + spam['matched']
        body = message.text or message.caption or ''
        if message.contact:
            body = f'{message.contact.first_name} {message.contact.phone_number}'
        save_event(cursor, self.scope, uid, origin, body, message=message,
                   translation=html.unescape(translation) if translation else None, reason=reason, through=through)
        if origin == 'in':
            cursor.execute("DELETE FROM desk_messages WHERE scope=? AND uid=? AND origin='hold' AND mid=?",
                           (self.scope, uid, message.message_id))

    def automatic(self, cursor, uid, response):
        config = self.config
        if response:
            kind = response['type']
            save_event(cursor, self.scope, uid, 'auto', response['response'] if kind == 'text' else '',
                       kind=kind, file_id=response['response'] if kind != 'text' else None)
        if config.presence == 'online' or response:
            return
        key = f'presence_{config.presence}_{uid}'
        if not self.engine.cache.add(key, True, expire=config.cooldown*60):
            return
        body = getattr(config, config.presence)
        try:
            self.engine.bot.send_message(uid, body)
        except Exception:
            self.engine.cache.delete(key)
            logger.warning('Unable to send availability message')
            return
        save_event(cursor, self.scope, uid, 'auto', body)

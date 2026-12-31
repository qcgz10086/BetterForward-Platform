"""Conversation, review queue and public landing page endpoints."""
from contextlib import contextmanager
import html
import json
from typing import Literal
from urllib.parse import quote

import requests
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from telebot import apihelper
from telebot.types import Message

from platform_app.deps import get_owned_bot
from platform_app.inbox import LATEST_CONVERSATIONS, Preferences, preferences, save_event
from platform_app.routers.bot_config import tenant, tenant_db
from src.utils.helpers import is_user_blocked
from src.utils.message_split import split_html_text

router = APIRouter(tags=['inbox'])
BASE = '/api/bots/{bot_id}/inbox'
FIELDS = '''m.id,m.uid,m.origin,m.kind,m.body,m.translation,m.links,m.created,m.edited,
            m.reason,m.revision,(m.file_id IS NOT NULL AND m.kind='photo') AS photo,m.file_id IS NOT NULL AS attached,
            p.name,p.username,v.nickname,v.bio,v.color'''
JOIN = ''' FROM desk_messages m LEFT JOIN desk_people p ON p.scope=m.scope AND p.uid=m.uid
           LEFT JOIN desk_profiles v ON v.scope=m.scope AND v.uid=m.uid '''


def event(row):
    item = dict(row)
    item['links'] = json.loads(item['links'])
    return item


@contextmanager
def active(manager, bot, scope):
    with tenant(manager, bot['id']) as (_, __, engine):
        if not engine or manager.row(bot['id'])['status'] != 'running':
            raise HTTPException(409, '请先启动机器人')
        if engine.group_id != scope:
            raise HTTPException(409, '收件方式已更改，请刷新页面')
        with tenant_db(manager, bot['id']) as db:
            yield engine, db


@router.get(BASE + '/settings')
def settings(request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot['id']) as db:
        return preferences(db)


class SettingsUpdate(Preferences):
    expected: Preferences | None = None


@router.put(BASE + '/settings')
def update_settings(body: SettingsUpdate, request: Request, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with manager.lock(bot['id']):
        with tenant_db(manager, bot['id']) as db:
            current = preferences(db)
            changes = body.model_dump(exclude={'expected'}, exclude_unset=True)
            if body.expected is not None:
                changes = {k: v for k, v in changes.items() if v != getattr(body.expected, k)}
                if any(getattr(current, k) not in (getattr(body.expected, k), v) for k, v in changes.items()):
                    raise HTTPException(409, '接待设置已在其他页面修改，请保留需要的内容，重新读取后再保存。')
            saved = current.model_copy(update=changes)
            db.execute('INSERT OR REPLACE INTO desk_settings(id,config) VALUES(1,?)', (saved.model_dump_json(),))
        if engine := manager.instances.get(bot['id']):
            engine.message_handler.inbox.config = saved
    return saved


@router.get('/api/public/pages/{bot_uid}')
def landing(bot_uid: str, request: Request, response: Response):
    manager = request.app.state.manager
    row = manager.routes.get(bot_uid)
    response.headers['Cache-Control'] = 'no-store'
    if row and row['status'] == 'running':
        with tenant_db(manager, row['id']) as db:
            config = preferences(db)
            if config.published:
                return {'name': config.title or row['tg_bot_name'], 'username': row['tg_bot_username'],
                        'hours': config.hours, 'introduction': config.introduction, 'color': config.color,
                        'button': config.button, 'presence': config.presence}
    raise HTTPException(404, '此主页暂未开放')


@router.get(BASE)
def conversations(request: Request, pending: bool = False, q: str = Query('', max_length=150),
                  offset: int = Query(0, ge=0), bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with tenant_db(manager, bot['id']) as db:
        scope = manager.row(bot['id'])['group_id'] or 0
        rows = db.execute('''WITH latest AS (
            ''' + LATEST_CONVERSATIONS + '''), page AS (
            SELECT ''' + FIELDS + ''',l.pending,t.note,b.user_id IS NOT NULL banned ''' + JOIN + '''
            JOIN latest l ON l.last_id=m.id
            LEFT JOIN topics t ON t.id=(SELECT min(id) FROM topics WHERE user_id=m.uid)
            LEFT JOIN blocked_users b ON b.user_id=m.uid
            WHERE (?=0 OR l.pending) AND (instr(lower(coalesce(p.name,'')||' '||coalesce(p.username,'')||' '||
                m.uid||' '||coalesce(t.note,'')||' '||coalesce(v.nickname,'')),lower(?))>0)
            ORDER BY m.id DESC LIMIT 41 OFFSET ?)
            SELECT page.*, totals.total_pending FROM (SELECT coalesce(sum(pending),0) total_pending FROM latest) totals
            LEFT JOIN page ON 1 ORDER BY page.id DESC''', (scope, pending, q, offset)).fetchall()
        total = rows[0]['total_pending']
        items = [event(r) for r in rows[:40] if r['id'] is not None]
        for item in items:
            del item['total_pending']
        holds = db.execute("SELECT count(*) FROM desk_messages WHERE scope=? AND origin='hold'", (scope,)).fetchone()[0]
        return {'items': items, 'more': len(rows)>40, 'scope': scope, 'holds': holds, 'pending': total}


class ReadAll(BaseModel):
    scope: int = Field(strict=True)


@router.post(BASE + '/read-all')
def mark_read(body: ReadAll, request: Request, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with tenant_db(manager, bot['id']) as db:
        if body.scope != (manager.row(bot['id'])['group_id'] or 0):
            raise HTTPException(409, '收件方式已更改，请刷新页面')
        # 在每个待回复会话的最后一条来信上记录已读位置，不新增聊天记录。
        result = db.execute('''UPDATE desk_messages SET replied_through=id WHERE id IN (
            SELECT max(id) FROM desk_messages WHERE scope=? AND origin='in'
            AND uid IN (SELECT uid FROM (''' + LATEST_CONVERSATIONS + ''') WHERE pending)
            GROUP BY uid)''', (body.scope, body.scope))
        return {'marked': result.rowcount}


@router.get(BASE + '/messages')
def messages(request: Request, uid: int | None = None, q: str = Query('', max_length=150),
             kind: Literal['all','hold','photos','links'] = 'all', before: int = 0, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with tenant_db(manager, bot['id']) as db:
        scope = manager.row(bot['id'])['group_id'] or 0
        where = ['m.scope=?', "m.origin='hold'" if kind == 'hold' else "m.origin!='hold'"]
        args = [scope]
        if uid is not None:
            where.append('m.uid=?')
            args.append(uid)
        if before:
            where.append('m.id<?')
            args.append(before)
        if kind == 'links':
            where.append("m.links!='[]'")
        if kind == 'photos':
            where.append("m.file_id IS NOT NULL AND m.kind='photo'")
        if q:
            where.append("instr(lower(m.body||' '||coalesce(m.translation,'')||' '||m.links),lower(?))>0")
            args.append(q)
        rows = db.execute('SELECT '+FIELDS+JOIN+' WHERE '+' AND '.join(where)+' ORDER BY m.id DESC LIMIT 51', args).fetchall()
        return {'items': [event(r) for r in rows[:50]], 'more': len(rows)>50, 'scope': scope}


MAX_ATTACHMENT = 10 * 1024 * 1024


def download_attachment(client, base_url, file_id):
    info = client.get_file(file_id)
    if info.file_size and info.file_size > MAX_ATTACHMENT:
        raise HTTPException(413, '附件超过 10 MiB')
    # TeleBot.download_file uses a process-wide file host and buffers the entire response.
    root = (base_url or 'https://api.telegram.org').rstrip('/').removesuffix('/bot{0}/{1}')
    path = info.file_path
    if not path or any(part in ('', '.', '..') for part in path.split('/')):
        raise HTTPException(502, 'Telegram 未提供有效的附件路径')
    url = f'{root}/file/bot{client.token}/{quote(path)}'
    data = bytearray()
    with requests.get(url, stream=True, timeout=(5, 15), allow_redirects=False, proxies=apihelper.proxy) as remote:
        if remote.status_code != 200:
            raise HTTPException(502, '暂时无法从 Telegram 获取附件')
        for chunk in remote.iter_content(65536):
            if len(data) + len(chunk) > MAX_ATTACHMENT:
                raise HTTPException(413, '附件超过 10 MiB')
            data.extend(chunk)
    if not data or (info.file_size and len(data) != info.file_size):
        raise HTTPException(502, '附件下载不完整，请重试')
    return bytes(data)


@router.get(BASE + '/photos/{item_id}')
def photo(item_id: int, request: Request, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with tenant_db(manager, bot['id']) as db:
        row = manager.row(bot['id'])
        result = db.execute('SELECT file_id,kind FROM desk_messages WHERE id=? AND scope=?',
                            (item_id, row['group_id'] or 0)).fetchone()
        if not result or not result[0]:
            raise HTTPException(404, '附件不存在')
    # Release the tenant lock before fetching the file so slow media cannot block replies.
    try:
        with manager.client(row) as client:
            data = download_attachment(client, row['tg_api_url'], result[0])
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, '暂时无法从 Telegram 获取附件') from None
    media_type = 'image/jpeg' if result[1] == 'photo' else 'application/octet-stream'
    return Response(data, media_type=media_type, headers={'Cache-Control':'private, no-store',
                    'X-Content-Type-Options':'nosniff', 'Content-Security-Policy':"default-src 'none'"})


class PersonalPage(BaseModel):
    nickname: str = Field('', max_length=40)
    bio: str = Field('', max_length=250)
    color: Literal['teal','blue','rose','violet'] = 'teal'


class PersonalRequest(BaseModel):
    challenge: str = Field(pattern=r'^[a-zA-Z0-9_-]{43}$')
    profile: PersonalPage | None = None


@router.post('/api/public/visitor/{bot_uid}')
def personal(bot_uid: str, body: PersonalRequest, request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    manager = request.app.state.manager
    bot = manager.routes.get(bot_uid)
    expired = HTTPException(410, '个人主页链接已失效，请重新发送 /profile')
    if not bot or bot['status'] != 'running':
        raise expired
    with tenant(manager, bot['id']) as (_, cache, engine), tenant_db(manager, bot['id']) as db:
        key = 'profile_' + body.challenge
        entry = cache.get(key)
        if not entry or not engine or entry[1] != engine.group_id or is_user_blocked(db, entry[0]):
            raise expired
        uid, scope = entry
        with engine.captcha_manager.user_lock(uid):
            current = f'profile_current_{uid}'
            if cache.get(current) != body.challenge or cache.get(key) != entry:
                raise expired
            if body.profile:
                profile = body.profile
                db.execute('INSERT OR REPLACE INTO desk_profiles(scope,uid,nickname,bio,color) VALUES(?,?,?,?,?)',
                           (scope, uid, profile.nickname.strip(), profile.bio.strip(), profile.color))
                db.commit()
                cache.delete(key)
                cache.delete(current)
            row = db.execute('SELECT nickname,bio,color FROM desk_profiles WHERE scope=? AND uid=?',
                             (scope, uid)).fetchone()
            return dict(row) if row else PersonalPage()


class Reply(BaseModel):
    scope: int
    through: int | None = Field(None, ge=0, le=2**63-1)
    text: str = Field(min_length=1, max_length=4096)


@router.post(BASE + '/reply/{uid}')
def reply(uid: int, body: Reply, request: Request, bot=Depends(get_owned_bot)):
    return send_reply(uid, body, request, bot)


@router.post(BASE + '/send-photo/{uid}')
def send_photo(uid: int, request: Request, scope: int = Form(...), image: UploadFile = File(...),
               through: int | None = Form(None, ge=0, le=2**63-1), bot=Depends(get_owned_bot)):
    data = image.file.read(MAX_ATTACHMENT + 1)
    if len(data) > MAX_ATTACHMENT:
        raise HTTPException(413, '图片不能超过 10 MiB')
    if not data.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
        raise HTTPException(422, '请选择 JPEG 或 PNG 图片')
    return send_reply(uid, Reply(scope=scope, text='图片', through=through), request, bot, data)


def send_reply(uid, body, request, bot, image=None):
    if not body.text.strip():
        raise HTTPException(422, '请输入消息')
    manager = request.app.state.manager
    with active(manager, bot, body.scope) as (engine, db):
        if not db.execute("SELECT 1 FROM desk_messages WHERE scope=? AND uid=? AND origin!='hold'",
                          (body.scope, uid)).fetchone():
            raise HTTPException(404, '找不到会话')
        if is_user_blocked(db, uid):
            raise HTTPException(409, '访客已封禁')
        handler = engine.message_handler
        cursor = db.cursor()
        through = body.through
        if through is None:
            through = handler.inbox.latest_incoming(cursor, uid)
        elif through and not db.execute("SELECT 1 FROM desk_messages WHERE id=? AND scope=? AND uid=? AND origin!='hold'",
                                        (through, body.scope, uid)).fetchone():
            raise HTTPException(409, '会话已变更，请刷新后再回复')
        ai = handler.ai if image is None else None
        target = ai.reply_language(uid, handler.cache, cursor) if ai else None

    # Only immutable inputs go to the provider. A bot can be paused or replaced during translation.
    translation = None
    if target and handler.ai_slots.acquire(blocking=False):
        try:
            translated, _, _ = ai.analyze(body.text, False, target, False)
            if translated:
                translation = '🌐 ' + html.escape(translated)
        finally:
            handler.ai_slots.release()

    with active(manager, bot, body.scope) as (engine, db):
        if engine.message_handler is not handler or (ai and handler.ai is not ai):
            raise HTTPException(409, '机器人或翻译设置已更改，请刷新后再回复')
        if is_user_blocked(db, uid):
            raise HTTPException(409, '访客已封禁')
        cursor = db.cursor()
        try:
            if image is None:
                engine.bot.send_message(uid, body.text)
            else:
                sent = engine.bot.send_photo(uid, image)
        except Exception as exc:
            manager.handle_telegram_error(bot['id'], exc)
            raise HTTPException(502, 'Telegram 发送失败，请检查机器人和访客状态') from None
        delivered = []
        warning = None
        if translation:
            for chunk in split_html_text(translation):
                try:
                    engine.bot.send_message(uid, chunk, parse_mode='HTML')
                    delivered.append(html.unescape(chunk))
                except Exception:
                    warning = '原文已送达，译文未完整送达'
                    break
        if image is not None:
            save_event(db, body.scope, uid, 'panel', '', kind='photo', file_id=sent.photo[-1].file_id, through=through)
        else:
            save_event(db, body.scope, uid, 'panel', body.text, translation=''.join(delivered) or None, through=through)
        handler.after_reply_sent(cursor, uid, None)
        return {'ok': True, 'warning': warning}


class Decision(BaseModel):
    scope: int
    revision: int
    action: Literal['release', 'spam', 'ham']


@router.post(BASE + '/review/{item_id}')
def review(item_id: int, body: Decision, request: Request, bot=Depends(get_owned_bot)):
    with active(request.app.state.manager, bot, body.scope) as (engine, db):
        query = 'SELECT * FROM desk_messages WHERE scope=? AND id=? AND revision=?'
        params = (body.scope, item_id, body.revision)
        row = db.execute(query, params).fetchone()
        if not row or row['origin'] not in ('hold','in'):
            raise HTTPException(409, '消息已变更，请刷新')
        uid = row['uid']
        with engine.captcha_manager.user_lock(uid):
            if not db.execute(query, params).fetchone():
                raise HTTPException(409, '消息已变更，请刷新')
            sample_id = item_id
            if body.action == 'release':
                if row['origin'] != 'hold':
                    raise HTTPException(409, '已放行')
                try:
                    message = Message.de_json(row['raw'])
                except (ValueError, KeyError, TypeError, AttributeError):
                    raise HTTPException(422, '原消息无法读取') from None
                if (message.chat.type != 'private' or message.chat.id != uid or message.from_user.id != uid
                        or message.message_id != row['mid'] or is_user_blocked(db, uid)
                        or engine.message_handler._get_denied_permissions(message)):
                    raise HTTPException(409, '访客已封禁或内容权限受限')
                message._approved = True
                if engine.message_handler.inbox.has_original(db, message, accepted=True):
                    engine.command_handler.handle_edit(message)
                else:
                    engine.message_handler.handle_message(message)
                accepted = db.execute("SELECT id FROM desk_messages WHERE scope=? AND uid=? AND mid=? AND origin='in'",
                                      (body.scope, uid, row['mid'])).fetchone()
                if not accepted or db.execute("SELECT 1 FROM desk_messages WHERE id=?", (item_id,)).fetchone():
                    raise HTTPException(502, '消息未放行，已保留在拦截箱')
                sample_id = accepted['id']
            elif row['origin'] == 'hold':
                if body.action != 'spam':
                    raise HTTPException(422, '请使用放行')
                db.execute('DELETE FROM desk_messages WHERE id=?', (item_id,))
            if row['body']:
                db.execute('INSERT OR REPLACE INTO desk_feedback(scope,message,label,body) VALUES(?,?,?,?)',
                           (body.scope, sample_id, int(body.action == 'spam'), row['body'][:512]))
                db.execute('DELETE FROM desk_feedback WHERE scope=? AND id NOT IN '
                           '(SELECT id FROM desk_feedback WHERE scope=? ORDER BY id DESC LIMIT 200)',
                           (body.scope, body.scope))
            db.commit()
    return {'ok': True}

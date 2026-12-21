"""Single-use web verification tied to an existing Telegram captcha session."""
import base64
from contextlib import contextmanager
import os
import secrets
import struct
import zlib
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup

from platform_app.routers.bot_config import tenant, tenant_db
from src.utils.helpers import is_user_blocked

router = APIRouter(tags=['verification'])


def issue(engine, base, bot_uid, uid, method):
    token = secrets.token_urlsafe(32)
    url = f'{base}/verify/{bot_uid}#{token}'
    label = '滑块验证' if method == 'slider' else 'Turnstile 验证'
    keyboard = InlineKeyboardMarkup().add(InlineKeyboardButton(label, url=url))
    sent = engine.bot.send_message(uid, '请在 5 分钟内打开下方链接完成验证。', reply_markup=keyboard)
    engine.captcha_manager.set_pending(uid, method, token, message_id=sent.message_id)
    engine.cache.set('web_' + token, (uid, 50 + secrets.randbelow(221)), expire=300)


def puzzle(x):
    """Render the target into the pixel data. Coordinates stay server-side."""
    def chunk(tag, data):
        return struct.pack('!I', len(data)) + tag + data + struct.pack('!I', zlib.crc32(tag + data))

    pixels = bytearray()
    noise = secrets.token_bytes(320*96)
    for y in range(96):
        pixels.append(0)
        for col in range(320):
            dx, dy = col-x, y-48
            inside = (abs(dx)<16 and abs(dy)<16) or dx*dx+(dy+16)**2 < 36
            light = (50 if inside else 166 + (col+y)//9) + noise[y*320+col]%32
            pixels.extend((light-32, light, light-4))
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B',320,96,8,2,0,0,0))
           + chunk(b'IDAT',zlib.compress(pixels)) + chunk(b'IEND', b''))
    return base64.b64encode(png).decode()


class Verification(BaseModel):
    challenge: str = Field(pattern=r'^[a-zA-Z0-9_-]{43}$')
    answer: str | None = Field(None, max_length=2048)


def verify_turnstile(answer, token, base):
    try:
        response = httpx.post('https://challenges.cloudflare.com/turnstile/v0/siteverify',
                              data={'secret': os.environ['TURNSTILE_SECRET_KEY'], 'response': answer}, timeout=6)
        result = response.raise_for_status().json()
    except (KeyError, ValueError, httpx.HTTPError):
        raise HTTPException(503, '验证服务暂不可用，请稍后重试') from None
    return (isinstance(result, dict) and result.get('success') is True and result.get('action') == 'visitor'
            and result.get('hostname') == urlsplit(base).hostname and result.get('cdata') == token)


EXPIRED = '验证已失效，请返回 Telegram 重新发送私信'


@contextmanager
def active_challenge(manager, bot_uid, token):
    row = manager.routes.get(bot_uid)
    if not row or row['status'] != 'running':
        raise HTTPException(410, EXPIRED)
    bot_id = row['id']
    with tenant(manager, bot_id) as (_, cache, engine):
        row = manager.routes.get(bot_uid)
        entry = cache.get('web_' + token)
        if not row or row['status'] != 'running' or not engine or not entry:
            raise HTTPException(410, EXPIRED)
        uid, target = entry
        captcha = engine.captcha_manager
        with captcha.user_lock(uid), tenant_db(manager, bot_id) as db:
            pending = captcha.get_pending(uid)
            if (not pending or pending.get('answer') != token or pending['type'] not in ('slider', 'turnstile')
                    or is_user_blocked(db, uid)):
                raise HTTPException(410, EXPIRED)
            yield captcha, cache, db, uid, target, pending


@router.post('/api/public/verify/{bot_uid}')
def verify(bot_uid: str, body: Verification, request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    manager = request.app.state.manager
    token = body.challenge
    with active_challenge(manager, bot_uid, token) as (_, _, _, uid, target, pending):
        method = pending['type']

    # Leave the bot available for moderation while Cloudflare processes the request.
    if body.answer is None:
        if method == 'slider':
            return {'method': method, 'image': puzzle(target)}
        return {'method': method, 'sitekey': os.getenv('TURNSTILE_SITE_KEY')}
    if method == 'slider':
        passed = (body.answer.isascii() and body.answer.isdecimal() and len(body.answer) <= 3
                  and abs(int(body.answer) - target) <= 5)
    else:
        passed = verify_turnstile(body.answer, token, manager.settings.public_base_url)

    with active_challenge(manager, bot_uid, token) as (captcha, cache, db, visitor, position, current):
        if (visitor, position, current) != (uid, target, pending):
            raise HTTPException(410, EXPIRED)
        key = 'web_' + token
        if not passed:
            attempts = cache.incr('attempt_' + token, default=0)
            cache.touch('attempt_' + token, expire=300)
            if attempts >= 3:
                captcha.clear_pending(uid)
                cache.delete(key)
                raise HTTPException(410, EXPIRED)
            raise HTTPException(422, f'验证未通过，还可尝试 {3-attempts} 次')
        if not cache.delete(key):
            raise HTTPException(410, EXPIRED)
        captcha.set_user_verified(uid, db)
        return {'ok': True}

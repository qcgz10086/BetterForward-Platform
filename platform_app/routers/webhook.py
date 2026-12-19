"""Telegram webhook authentication and bounded asynchronous dispatch."""

import hmac
import json

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from telebot import types


router = APIRouter(tags=["webhook"])


def accepted() -> Response:
    return Response(content=b'{"ok":true}', media_type="application/json")


def verify_secret(request: Request, expected: str):
    provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not provided.isascii() or not hmac.compare_digest(provided, expected):
        raise HTTPException(403, "Invalid webhook secret")


async def parse_update(request: Request):
    raw = await request.body()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(413, "Update is too large")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or type(data.get("update_id")) is not int:
            raise ValueError("Missing or invalid update ID")
        return types.Update.de_json(data)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise HTTPException(400, "Invalid Telegram update") from exc


@router.post("/webhook/master")
async def receive_master_update(request: Request):
    master = request.app.state.master
    if not master.bot:
        raise HTTPException(404, "Master bot is not configured")
    verify_secret(request, master.secret)
    update = await parse_update(request)
    if not master.submit(update):
        raise HTTPException(503, "Master bot is busy")
    return accepted()


@router.post("/webhook/{bot_uid}")
async def receive_update(bot_uid: str, request: Request):
    manager = request.app.state.manager
    row = manager.routes.get(bot_uid)
    if row is None:
        raise HTTPException(404, "Bot not found")
    verify_secret(request, row["webhook_secret"])
    update = await parse_update(request)
    if row["status"] in ("stopped", "error") and update.my_chat_member:
        await run_in_threadpool(manager.capture_inactive_group, bot_uid, row["id"], update)
        return accepted()
    if not row["is_enabled"] or row["status"] == "stopped":
        return accepted()
    if row["status"] == "error":
        raise HTTPException(503, "Bot is unavailable; retry update")
    if not manager.dispatcher.enqueue(row["id"], update):
        raise HTTPException(503, "Dispatcher is busy; retry update")
    return accepted()

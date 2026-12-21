"""Hosted bot CRUD and connectivity checks."""

import time
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from platform_app.bot_manager import GROUP_ERROR, MASTER_CONFLICT, TOKEN_ERROR
from platform_app.db import connection
from platform_app.deps import get_current_user, get_owned_bot
from platform_app.security import encrypt_bot_token


router = APIRouter(prefix="/api/bots", tags=["bots"])


class CreateBotBody(BaseModel):
    token: str = Field(min_length=8, max_length=256)
    language: Literal["zh_CN", "en_US", "ja_JP"] = "zh_CN"
    group_id: int | None = Field(default=None, lt=0, ge=-(2**52))
    panel_only: bool = False
    tg_api_url: str = ""

    @field_validator("tg_api_url")
    @classmethod
    def validate_api_url(cls, value):
        value = value.strip()
        parsed = urlparse(value)
        if value and (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.port == 0
                      or parsed.query or parsed.fragment or any(c.isspace() for c in value)):
            raise ValueError("请填写完整的 HTTP 或 HTTPS API 根地址")
        return value.rstrip("/")


class UpdateBotBody(BaseModel):
    token: str | None = Field(default=None, min_length=8, max_length=256)
    language: Literal["zh_CN", "en_US", "ja_JP"] | None = None
    group_id: int | None = Field(default=None, lt=0, ge=-(2**52))
    panel_only: bool | None = None
    tg_api_url: str | None = None

    @field_validator("tg_api_url")
    @classmethod
    def validate_api_url(cls, value):
        return CreateBotBody.validate_api_url(value) if value is not None else value


class ToggleBody(BaseModel):
    enabled: bool


@router.get("")
def list_bots(request: Request, user=Depends(get_current_user)):
    from platform_app.routers.bot_config import bot_stats

    manager = request.app.state.manager
    with connection() as conn:
        rows = conn.execute("SELECT * FROM tenant_bots WHERE owner_id=? ORDER BY id DESC",
                            (user["id"],)).fetchall()
    result = []
    for row in rows:
        bot = manager.public_bot(dict(row))
        try:
            bot["stats"] = bot_stats(manager, row["id"])
        except HTTPException as exc:
            if exc.status_code == 404:
                continue  # Removed since the list was read.
            if exc.status_code != 503:
                raise
            bot.update(status="error", status_message=exc.detail, stats=None)
        result.append(bot)
    return result


@router.post("", status_code=201)
def create_bot(body: CreateBotBody, request: Request, user=Depends(get_current_user)):
    return request.app.state.manager.create_bot(user, **body.model_dump())


@router.get("/{bot_id}")
def get_bot(request: Request, bot=Depends(get_owned_bot)):
    return request.app.state.manager.public_bot(bot)


@router.get("/{bot_id}/candidate-groups")
def candidate_groups(bot=Depends(get_owned_bot)):
    with connection() as conn:
        rows = conn.execute("SELECT * FROM candidate_groups WHERE bot_id=? ORDER BY detected_at DESC",
                            (bot["id"],)).fetchall()
    return [dict(row) for row in rows]


@router.put("/{bot_id}")
def update_bot(body: UpdateBotBody, request: Request, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    values = body.model_dump(exclude_unset=True)
    values = {
        key: value for key, value in values.items()
        if not (key in ("token", "language") and value is None)
    }
    if values.get("tg_api_url") is None and "tg_api_url" in values:
        values["tg_api_url"] = ""
    if not values:
        return manager.public_bot(bot)
    with manager.lock(bot["id"]):
        current = manager.row(bot["id"])
        if manager.master_id and manager.master_id in (
                str(current["tg_bot_id"]), (values.get("token") or "").partition(":")[0]):
            raise HTTPException(409, MASTER_CONFLICT)
        if values.get('panel_only') is None:
            values.pop('panel_only', None)
        if values.get('panel_only'):
            if values.get('group_id'):
                raise HTTPException(422, '请选择一种收件方式')
            values['group_id'] = None
        elif values.get('group_id'):
            values['panel_only'] = False
        proposed = {**current, **values}
        if "token" in values:
            proposed["encrypted_token"] = encrypt_bot_token(values.pop("token"))
        failure = TOKEN_ERROR
        try:
            with manager.client(proposed) as client:
                me = client.get_me()
                if me.id != bot["tg_bot_id"]:
                    raise HTTPException(422, "新 Token 必须属于当前机器人")
                values.update(tg_bot_username=me.username, tg_bot_name=me.first_name)
                if proposed["group_id"]:
                    failure = GROUP_ERROR
                    chat, _ = manager.validate_group(client, proposed["group_id"], me)
                    values["group_title"] = chat.title
                elif "group_id" in values:
                    values["group_title"] = None
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, failure) from exc
        values["encrypted_token"] = proposed["encrypted_token"]
        values["updated_at"] = int(time.time())
        if not current["group_id"] and proposed["group_id"]:
            manager.keyword_detector(current)
        if current["group_id"] and current["group_id"] != proposed["group_id"]:
            # A previously stopped bot may predate the group marker.
            with connection(manager.storage_path(bot["id"])) as conn:
                conn.execute("INSERT INTO settings(key,value) SELECT 'platform_group_id',? "
                             "WHERE NOT EXISTS (SELECT 1 FROM settings WHERE key='platform_group_id')",
                             (str(current["group_id"]),))
                conn.commit()
        with connection() as conn:
            assignments = ",".join(f"{key}=?" for key in values)
            conn.execute(f"UPDATE tenant_bots SET {assignments} WHERE id=?", (*values.values(), bot["id"]))
            conn.commit()
        manager.reload_bot(bot["id"])
        return manager.public_bot(manager.row(bot["id"]))


@router.post("/{bot_id}/toggle")
def toggle_bot(body: ToggleBody, request: Request, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with manager.lock(bot["id"]):
        with connection() as conn:
            conn.execute("UPDATE tenant_bots SET is_enabled=?,updated_at=? WHERE id=?",
                         (body.enabled, int(time.time()), bot["id"]))
            conn.commit()
        manager.reload_bot(bot["id"])
        return manager.public_bot(manager.row(bot["id"]))


@router.post("/{bot_id}/check")
def check_bot(request: Request, bot=Depends(get_owned_bot)):
    return request.app.state.manager.check(bot["id"])


@router.delete("/{bot_id}", status_code=204)
def delete_bot(request: Request, bot=Depends(get_owned_bot)):
    request.app.state.manager.delete_bot(bot["id"])

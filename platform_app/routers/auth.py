"""Password and Telegram authentication endpoints."""

import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from platform_app.db import connection, get_platform_setting
from platform_app.deps import get_current_user
from platform_app.security import (
    InvalidTelegramData,
    create_access_token,
    hash_password,
    verify_password,
    verify_tg_widget_data,
    verify_tma_init_data,
)
from platform_app.settings import get_settings


router = APIRouter(prefix="/api/auth", tags=["auth"])


class TmaLoginBody(BaseModel):
    init_data: str
    invite_code: str | None = None


class WidgetLoginBody(BaseModel):
    tg_data: dict
    invite_code: str | None = None


class RegisterBody(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    display_name: str | None = Field(default=None, max_length=120)
    invite_code: str | None = None


class LoginBody(BaseModel):
    username: str
    password: str


class ProfileBody(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    username: str | None = Field(default=None, min_length=3, max_length=64)
    new_password: str | None = Field(default=None, min_length=8, max_length=256)
    current_password: str | None = None


class BindTelegramBody(BaseModel):
    init_data: str | None = None
    tg_data: dict | None = None


def _public_user(conn, user_id: int):
    row = conn.execute(
        """SELECT id, username, tg_user_id, tg_username, tg_photo_url, display_name,
                  role, max_bots, is_active, created_at, last_login_at
           FROM users WHERE id = ?""",
        (user_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    result = dict(row)
    result["bot_count"] = conn.execute(
        "SELECT COUNT(*) FROM tenant_bots WHERE owner_id = ?", (user_id,)
    ).fetchone()[0]
    return result


def _login_payload(user_id: int):
    with connection() as conn:
        user = _public_user(conn, user_id)
    if not user["is_active"]:
        raise HTTPException(status_code=403, detail="Account is disabled")
    return {"access_token": create_access_token(user_id), "token_type": "bearer", "user": user}


def _invite_from_start_param(invite_code: str | None, start_param: str | None):
    code = (invite_code or "").strip()
    if code:
        return code
    if start_param and start_param.startswith("inv_"):
        return start_param[4:]
    return None


def _consume_invite(conn, invite_code: str | None):
    if not invite_code:
        raise HTTPException(status_code=428, detail="INVITE_REQUIRED")
    now = int(time.time())
    updated = conn.execute(
        """UPDATE invite_codes SET used_count = used_count + 1
           WHERE code = ? AND used_count < max_uses
             AND (expires_at IS NULL OR expires_at > ?)""",
        (invite_code, now),
    )
    if updated.rowcount != 1:
        raise HTTPException(status_code=403, detail="Invite code is invalid or expired",
                            headers={"X-BetterForward-Error": "INVITE_INVALID"})


def _login_or_create_telegram_user(profile: dict, invite_code: str | None):
    settings = get_settings()
    with connection(settings.platform_db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT id, is_active FROM users WHERE tg_user_id = ?",
            (profile["tg_user_id"],),
        ).fetchone()
        now = int(time.time())
        if row:
            if not row["is_active"]:
                raise HTTPException(status_code=403, detail="Account is disabled")
            conn.execute(
                """UPDATE users SET tg_username = ?, tg_photo_url = ?,
                          display_name = COALESCE(NULLIF(TRIM(display_name), ''), ?),
                          last_login_at = ? WHERE id = ?""",
                (profile.get("username"), profile.get("photo_url"),
                 profile["display_name"] or str(profile["tg_user_id"]), now, row["id"]),
            )
            user_id = row["id"]
        else:
            mode = get_platform_setting(conn, "registration_mode", "invite_only")
            if mode == "closed":
                raise HTTPException(status_code=403, detail="Registration is closed")
            if mode == "invite_only":
                _consume_invite(conn, invite_code)
            elif mode != "open":
                raise HTTPException(status_code=500, detail="Invalid registration mode")
            cursor = conn.execute(
                """INSERT INTO users
                   (tg_user_id, tg_username, tg_photo_url, display_name, role,
                    max_bots, is_active, created_at, last_login_at)
                   VALUES (?, ?, ?, ?, 'user', ?, 1, ?, ?)""",
                (profile["tg_user_id"], profile.get("username"), profile.get("photo_url"),
                 profile["display_name"] or str(profile["tg_user_id"]),
                 int(get_platform_setting(conn, "default_max_bots", "3")), now, now),
            )
            user_id = cursor.lastrowid
        conn.commit()
    return _login_payload(user_id)


def _verify_tma(init_data: str):
    token = get_settings().telegram_login_token
    if not token:
        raise HTTPException(status_code=503, detail="Telegram Mini App login is not configured")
    try:
        return verify_tma_init_data(init_data, token)
    except InvalidTelegramData as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def _verify_widget(tg_data: dict):
    token = get_settings().telegram_login_token
    if not token:
        raise HTTPException(status_code=503, detail="Telegram Login Widget is not configured")
    try:
        return verify_tg_widget_data(tg_data, token)
    except InvalidTelegramData as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.get("/public-config")
def public_config():
    settings = get_settings()
    with connection() as conn:
        mode = get_platform_setting(conn, "registration_mode", "invite_only")
        username = get_platform_setting(conn, "master_bot_username")
    return {
        "registration_mode": mode,
        "master_bot_username": username,
        "tg_login_enabled": bool(settings.telegram_login_token),
        "telegram_https_configured": settings.telegram_https_configured,
    }


@router.get("/widget-status")
def widget_status(request: Request):
    with connection() as conn:
        username = get_platform_setting(conn, "master_bot_username")
    return {"available": request.app.state.master.widget_available(username)}


@router.post("/tma")
def tma_login(body: TmaLoginBody):
    profile = _verify_tma(body.init_data)
    invite = _invite_from_start_param(body.invite_code, profile.get("start_param"))
    return _login_or_create_telegram_user(profile, invite)


@router.post("/tg-widget")
def widget_login(body: WidgetLoginBody):
    profile = _verify_widget(body.tg_data)
    return _login_or_create_telegram_user(
        profile, _invite_from_start_param(body.invite_code, profile.get("start_param"))
    )


@router.post("/register")
def register(body: RegisterBody):
    settings = get_settings()
    now = int(time.time())
    with connection(settings.platform_db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        mode = get_platform_setting(conn, "registration_mode", "invite_only")
        if mode == "closed":
            raise HTTPException(status_code=403, detail="Registration is closed")
        if mode == "invite_only":
            _consume_invite(conn, body.invite_code.strip() if body.invite_code else None)
        elif mode != "open":
            raise HTTPException(status_code=500, detail="Invalid registration mode")
        if len(body.username.strip()) < 3:
            raise HTTPException(status_code=422, detail="Username must contain at least 3 characters")
        try:
            cursor = conn.execute(
                """INSERT INTO users
                   (username, password_hash, display_name, role, max_bots,
                    is_active, created_at, last_login_at)
                   VALUES (?, ?, ?, 'user', ?, 1, ?, ?)""",
                (body.username.strip(), hash_password(body.password),
                 (body.display_name or "").strip() or body.username.strip(),
                 int(get_platform_setting(conn, "default_max_bots", "3")),
                 now, now),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Username is already in use") from exc
        user_id = cursor.lastrowid
        conn.commit()
    return _login_payload(user_id)


@router.post("/login")
def password_login(body: LoginBody):
    with connection() as conn:
        row = conn.execute(
            "SELECT id, password_hash, is_active FROM users WHERE username = ?",
            (body.username.strip(),),
        ).fetchone()
        if row is None or not row["password_hash"] or not verify_password(
                row["password_hash"], body.password):
            raise HTTPException(status_code=401, detail="Invalid username or password")
        if not row["is_active"]:
            raise HTTPException(status_code=403, detail="Account is disabled")
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?",
                     (int(time.time()), row["id"]))
        conn.commit()
        user_id = row["id"]
    return _login_payload(user_id)


@router.get("/me")
def get_me(current_user=Depends(get_current_user)):
    with connection() as conn:
        return _public_user(conn, current_user["id"])


@router.put("/profile")
def update_profile(body: ProfileBody, current_user=Depends(get_current_user)):
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        with connection() as conn:
            return _public_user(conn, current_user["id"])
    with connection() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?", (current_user["id"],)
        ).fetchone()
        if "new_password" in changes:
            if row["password_hash"] and not verify_password(
                    row["password_hash"], changes.get("current_password") or ""):
                raise HTTPException(status_code=403, detail="Current password is incorrect")
            changes["password_hash"] = hash_password(changes.pop("new_password"))
        changes.pop("current_password", None)
        fields = {key: value for key, value in changes.items()
                  if key in {"display_name", "username", "password_hash"}}
        if "display_name" in fields:
            fields["display_name"] = fields["display_name"].strip()
            if not fields["display_name"]:
                raise HTTPException(status_code=422, detail="Display name cannot be empty")
        if "username" in fields and fields["username"] is not None:
            fields["username"] = fields["username"].strip()
            if len(fields["username"]) < 3:
                raise HTTPException(status_code=422, detail="Username must contain at least 3 characters")
        if fields:
            assignments = ", ".join(f"{key} = ?" for key in fields)
            try:
                conn.execute(
                    f"UPDATE users SET {assignments} WHERE id = ?",
                    (*fields.values(), current_user["id"]),
                )
            except sqlite3.IntegrityError as exc:
                raise HTTPException(status_code=409, detail="Username is already in use") from exc
        conn.commit()
        return _public_user(conn, current_user["id"])


@router.post("/bind-tg")
def bind_telegram(body: BindTelegramBody, current_user=Depends(get_current_user)):
    if bool(body.init_data) == bool(body.tg_data):
        raise HTTPException(status_code=422, detail="Provide exactly one Telegram credential")
    profile = _verify_tma(body.init_data) if body.init_data else _verify_widget(body.tg_data)
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        linked = conn.execute("SELECT tg_user_id FROM users WHERE id=?", (current_user["id"],)).fetchone()
        if linked["tg_user_id"] not in (None, profile["tg_user_id"]):
            raise HTTPException(409, "请先解绑当前 Telegram 账号")
        existing = conn.execute(
            "SELECT id FROM users WHERE tg_user_id = ?", (profile["tg_user_id"],)
        ).fetchone()
        if existing and existing["id"] != current_user["id"]:
            raise HTTPException(status_code=409, detail="Telegram account is already linked")
        conn.execute(
            """UPDATE users SET tg_user_id = ?, tg_username = ?, tg_photo_url = ?
               WHERE id = ?""",
            (profile["tg_user_id"], profile.get("username"), profile.get("photo_url"),
             current_user["id"]),
        )
        conn.commit()
        return _public_user(conn, current_user["id"])


class UnbindTelegramBody(BaseModel):
    current_password: str


@router.post("/unbind-tg")
def unbind_telegram(body: UnbindTelegramBody, current_user=Depends(get_current_user)):
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute("SELECT username,password_hash FROM users WHERE id=?",
                               (current_user["id"],)).fetchone()
        if not account["username"] or not account["password_hash"]:
            raise HTTPException(409, "请先设置网页登录用户名和密码")
        if not verify_password(account["password_hash"], body.current_password):
            raise HTTPException(403, "当前密码错误")
        conn.execute("UPDATE users SET tg_user_id=NULL,tg_username=NULL,tg_photo_url=NULL WHERE id=?",
                     (current_user["id"],))
        conn.commit()
        return _public_user(conn, current_user["id"])

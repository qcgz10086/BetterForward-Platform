"""Administrator APIs for user access, registration, and invite codes."""

import re
import httpx
import secrets
import sqlite3
import string
import time

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from typing import Literal
from pydantic import BaseModel, Field

from platform_app.db import connection, get_platform_setting, set_platform_setting
from platform_app.deps import require_admin
from platform_app.security import hash_password


router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get('/version')
def check_version(user=Depends(require_admin)):
    from src.version import VERSION
    branch = 'beta' if VERSION.startswith('beta-') else 'main'
    try:
        result = httpx.get('https://api.github.com/repos/qcgz10086/BetterForward-Platform/commits/' + branch,
                           timeout=6).raise_for_status().json()
        sha = result['sha']
        if not re.fullmatch('[0-9a-f]{40}', sha):
            raise ValueError('Invalid commit')
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(502, f'当前版本 {VERSION}。暂时无法查询 GitHub，请稍后重试') from None
    local = VERSION.removeprefix('beta-').lower()
    same = sha.startswith(local) if re.fullmatch('[0-9a-f]{7,40}', local) else None
    return {'current': VERSION, 'branch': branch, 'latest': sha, 'same': same}


class PlatformSettingsBody(BaseModel):
    registration_mode: str | None = None
    default_max_bots: int | None = Field(default=None, ge=1, le=100)


class UserCreateBody(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    display_name: str = Field(min_length=1, max_length=120)
    role: str = "user"
    max_bots: int = Field(default=3, ge=0, le=100)


class UserUpdateBody(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    role: str | None = None
    max_bots: int | None = Field(default=None, ge=0, le=100)
    is_active: bool | None = None
    new_password: str | None = Field(default=None, min_length=8, max_length=256)


class InviteCreateBody(BaseModel):
    count: int = Field(default=1, ge=1, le=100)
    max_uses: int = Field(default=1, ge=1, le=10000)
    expires_at: int | None = None
    note: str | None = Field(default=None, max_length=300)


def _user_row(row):
    result = dict(row)
    result.pop("password_hash", None)
    return result


def _require_other_admin(conn, user_id):
    if not conn.execute("SELECT 1 FROM users WHERE role='admin' AND is_active=1 AND id<>?",
                        (user_id,)).fetchone():
        raise HTTPException(409, "至少需要保留一名启用的管理员")


@router.get("/overview")
def overview(request: Request, admin=Depends(require_admin)):
    with connection() as conn:
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        bots = conn.execute("SELECT COUNT(*) FROM tenant_bots").fetchone()[0]
        running = conn.execute(
            "SELECT COUNT(*) FROM tenant_bots WHERE status = 'running'"
        ).fetchone()[0]
        errors = conn.execute(
            "SELECT COUNT(*) FROM tenant_bots WHERE status = 'error'"
        ).fetchone()[0]
    return {"users": users, "bots": bots, "running_bots": running, "error_bots": errors,
            "queue": request.app.state.manager.dispatcher.get_stats()}


@router.get("/settings")
def get_settings_api(admin=Depends(require_admin)):
    with connection() as conn:
        return {
            "registration_mode": get_platform_setting(conn, "registration_mode", "invite_only"),
            "default_max_bots": int(get_platform_setting(conn, "default_max_bots", "3")),
        }


@router.put("/settings")
def update_settings(body: PlatformSettingsBody, admin=Depends(require_admin)):
    values = body.model_dump(exclude_unset=True, exclude_none=True)
    if "registration_mode" in values and values["registration_mode"] not in {
        "invite_only", "open", "closed"
    }:
        raise HTTPException(status_code=422, detail="Invalid registration mode")
    with connection() as conn:
        for key, value in values.items():
            set_platform_setting(conn, key, value)
        conn.commit()
        return {
            "registration_mode": get_platform_setting(conn, "registration_mode", "invite_only"),
            "default_max_bots": int(get_platform_setting(conn, "default_max_bots", "3")),
        }


@router.get("/users")
def list_users(q: str | None = None, limit: int = 100, offset: int = 0,
               admin=Depends(require_admin)):
    limit = min(max(limit, 1), 200)
    offset = max(offset, 0)
    with connection() as conn:
        if q:
            rows = conn.execute(
                """SELECT u.*, (SELECT COUNT(*) FROM tenant_bots b WHERE b.owner_id = u.id) AS bot_count
                   FROM users u WHERE u.username LIKE ? OR u.display_name LIKE ?
                   ORDER BY u.id DESC LIMIT ? OFFSET ?""",
                (f"%{q}%", f"%{q}%", limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT u.*, (SELECT COUNT(*) FROM tenant_bots b WHERE b.owner_id = u.id) AS bot_count
                   FROM users u ORDER BY u.id DESC LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
        return [_user_row(row) for row in rows]


@router.post("/users", status_code=201)
def create_user(body: UserCreateBody, admin=Depends(require_admin)):
    if len(body.username.strip()) < 3 or not body.display_name.strip():
        raise HTTPException(422, "Enter a valid username and display name")
    if body.role not in {"admin", "user"}:
        raise HTTPException(status_code=422, detail="Invalid user role")
    with connection() as conn:
        try:
            cursor = conn.execute(
                """INSERT INTO users
                   (username, password_hash, display_name, role, max_bots,
                    is_active, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?)""",
                (body.username.strip(), hash_password(body.password), body.display_name.strip(),
                 body.role, body.max_bots, int(time.time())),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Username is already in use") from exc
        row = conn.execute("SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)).fetchone()
        conn.commit()
        return _user_row(row)


@router.put("/users/{user_id}")
def update_user(user_id: int, body: UserUpdateBody, request: Request, admin=Depends(require_admin)):
    values = body.model_dump(exclude_unset=True, exclude_none=True)
    if not values:
        raise HTTPException(status_code=422, detail="No user fields provided")
    if values.get("role") not in (None, "admin", "user"):
        raise HTTPException(status_code=422, detail="Invalid user role")
    if values.get("new_password"):
        values["password_hash"] = hash_password(values.pop("new_password"))
    else:
        values.pop("new_password", None)
    if values.get("display_name") is not None:
        values["display_name"] = values["display_name"].strip()
        if not values["display_name"]:
            raise HTTPException(status_code=422, detail="Display name cannot be empty")
    columns = {
        "display_name": "display_name",
        "role": "role",
        "max_bots": "max_bots",
        "is_active": "is_active",
        "password_hash": "password_hash",
    }
    updates = {columns[key]: int(value) if key == "is_active" else value
               for key, value in values.items() if key in columns}
    if not updates:
        raise HTTPException(status_code=422, detail="No valid user fields provided")
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        target = conn.execute("SELECT role,is_active FROM users WHERE id=?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="User not found")
        if (target["role"] == "admin" and target["is_active"]
                and (updates.get("role") == "user" or updates.get("is_active") == 0)):
            _require_other_admin(conn, user_id)
        assignments = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(f"UPDATE users SET {assignments} WHERE id = ?",
                     (*updates.values(), user_id))
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        conn.commit()
    manager = request.app.state.manager
    if "is_active" in updates:
        with connection() as conn:
            bots = conn.execute("SELECT id FROM tenant_bots WHERE owner_id=?", (user_id,)).fetchall()
        for bot in bots:
            manager.reload_bot(bot[0])
        manager.refresh_routes()
    return _user_row(row)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: int, request: Request, admin=Depends(require_admin)):
    if user_id == admin["id"]:
        raise HTTPException(status_code=409, detail="Cannot delete the active administrator")
    with connection() as conn:
        bots = conn.execute("SELECT id FROM tenant_bots WHERE owner_id=?", (user_id,)).fetchall()
    for bot in bots:
        request.app.state.manager.delete_bot(bot[0])
    with connection() as conn:
        # Webhook removal runs outside the transaction. Recheck before a cascading delete.
        conn.execute("BEGIN IMMEDIATE")
        _require_other_admin(conn, user_id)
        if conn.execute("SELECT 1 FROM tenant_bots WHERE owner_id=?", (user_id,)).fetchone():
            raise HTTPException(409, "清理期间该账户接入了新机器人。请刷新列表，核对后重试删除。")
        result = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="User not found")
        conn.commit()


def _new_invite_code(conn):
    alphabet = string.ascii_uppercase + string.digits
    for _ in range(20):
        code = "INV-" + "".join(secrets.choice(alphabet) for _ in range(8))
        if conn.execute("SELECT 1 FROM invite_codes WHERE code = ?", (code,)).fetchone() is None:
            return code
    raise HTTPException(status_code=500, detail="Unable to generate a unique invite code")


def _invite_dict(row, master_username):
    result = dict(row)
    result["invite_url"] = (
        f"https://t.me/{master_username}?start=inv_{result['code']}" if master_username else None
    )
    return result


@router.get("/invites")
def list_invites(admin=Depends(require_admin)):
    with connection() as conn:
        username = get_platform_setting(conn, "master_bot_username")
        rows = conn.execute("SELECT * FROM invite_codes ORDER BY created_at DESC").fetchall()
        return [_invite_dict(row, username) for row in rows]


@router.post("/invites", status_code=201)
def create_invites(body: InviteCreateBody, admin=Depends(require_admin)):
    if body.expires_at is not None and body.expires_at <= int(time.time()):
        raise HTTPException(status_code=422, detail="Invite expiry must be in the future")
    with connection() as conn:
        username = get_platform_setting(conn, "master_bot_username")
        created = []
        for _ in range(body.count):
            code = _new_invite_code(conn)
            conn.execute(
                """INSERT INTO invite_codes
                   (code, note, max_uses, used_count, expires_at, created_by, created_at)
                   VALUES (?, ?, ?, 0, ?, ?, ?)""",
                (code, body.note, body.max_uses, body.expires_at, admin["id"], int(time.time())),
            )
            row = conn.execute("SELECT * FROM invite_codes WHERE code = ?", (code,)).fetchone()
            created.append(_invite_dict(row, username))
        conn.commit()
        return created


@router.delete("/invites/{code}", status_code=204)
def delete_invite(code: str, admin=Depends(require_admin)):
    with connection() as conn:
        result = conn.execute("DELETE FROM invite_codes WHERE code = ?", (code,))
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Invite code not found")
        conn.commit()


@router.post("/import-legacy", status_code=201)
def import_legacy_api(request: Request, owner_id: int = Form(...), token: str = Form(...),
                      group_id: int = Form(..., lt=0, ge=-(2**52)),
                      language: Literal["zh_CN", "en_US", "ja_JP"] = Form("zh_CN"),
                      database: UploadFile = File(...), keywords: UploadFile | None = File(None),
                      admin=Depends(require_admin)):
    from platform_app.legacy_import import import_legacy

    data = database.file.read(128 * 1024 * 1024 + 1)
    keyword_data = keywords.file.read(2 * 1024 * 1024 + 1) if keywords else None
    if len(data) > 128 * 1024 * 1024 or (keyword_data and len(keyword_data) > 2 * 1024 * 1024):
        raise HTTPException(413, "Database limit is 128 MiB; keywords limit is 2 MiB")
    return import_legacy(request.app.state.manager, owner_id, token, group_id, language, data, keyword_data)

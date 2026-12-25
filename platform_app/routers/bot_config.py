"""Tenant settings and visitor APIs using the original engine's storage contract."""

from contextlib import contextmanager
from datetime import datetime, timedelta
import re
import sqlite3
import time
from typing import Literal

from diskcache import Cache
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator
import pytz

from platform_app.ai import load_ai
from platform_app.inbox import LATEST_CONVERSATIONS, preferences
from platform_app.deps import get_owned_bot
from src.config import current_language_var
from src.database import Database
from src.utils.captcha import (
    MAX_VERIFICATION_DAYS, clear_cached_challenge, dump_captcha_config, method_configured, parse_captcha_config,
    publish_captcha_config, publish_tguard_setting, valid_tguard_url, verification_days,
)
from src.utils.permissions import PermissionManager, PERMISSION_KEYS
from src.utils.stats import get_summary


router = APIRouter(prefix="/api/bots/{bot_id}", tags=["configuration"])
GENERAL_KEYS = {"default_message", "time_zone", "blocked_user_reply_enabled",
                "blocked_user_reply_message", "tguard_api_url", "tguard_api_key"}
TGUARD_KEYS = {"tguard_api_url", "tguard_api_key"}


@contextmanager
def tenant(manager, bot_id):
    with manager.lock(bot_id):
        instance = manager.instances.get(bot_id)
        directory = manager.tenant_dir(bot_id)
        path = manager.storage_path(bot_id)
        database = instance.database if instance else Database(str(path))
        cache = instance.cache if instance else Cache(str(directory / "cache"))
        language = instance.language if instance else manager.row(bot_id)["language"]
        context = current_language_var.set(language)
        try:
            yield database, cache, instance
        finally:
            current_language_var.reset(context)
            cache.close()


@contextmanager
def tenant_db(manager, bot_id):
    with manager.lock(bot_id):
        path = manager.storage_path(bot_id)
        try:
            conn = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=30)
            try:
                conn.row_factory = sqlite3.Row
                yield conn
                conn.commit()
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise HTTPException(503, "租户数据库暂时无法读写，请检查数据文件") from exc


def bot_stats(manager, bot_id):
    with tenant_db(manager, bot_id) as conn:
        tz_row = conn.execute("SELECT value FROM settings WHERE key='time_zone'").fetchone()
        days_row = conn.execute("SELECT value FROM settings WHERE key='captcha_verification_days'").fetchone()
        try:
            tz = pytz.timezone(tz_row[0]) if tz_row and tz_row[0] else pytz.UTC
            days = int(days_row[0] or 0) if days_row else 0
        except (pytz.UnknownTimeZoneError, TypeError, ValueError) as exc:
            raise HTTPException(503, "请检查机器人的时区和验证有效天数") from exc
        summary = get_summary(conn.cursor(), tz, time.time() - days * 86400 if days else 0)
        start = datetime.now(tz).date() - timedelta(days=13)
        rows = conn.execute("SELECT * FROM daily_stats WHERE day>=? ORDER BY day", (str(start),)).fetchall()
        daily = {r["day"]: dict(r) for r in rows}
        summary["daily"] = [daily.get(str(start + timedelta(days=i)),
                           {"day": str(start + timedelta(days=i)), "incoming": 0, "outgoing": 0})
                            for i in range(14)]
        scope = manager.row(bot_id)["group_id"] or 0
        summary["pending"] = conn.execute(
            "SELECT coalesce(sum(pending),0) FROM (" + LATEST_CONVERSATIONS + ")", (scope,)
        ).fetchone()[0]
        summary["presence"] = preferences(conn).presence
        config, _, _ = load_ai(bot_id)
        summary["moderation"] = bool(config and config.moderation)
        summary["translation"] = bool(config and config.translation)
        # Count messages still in the review queue by local calendar day.
        midnight = tz.localize(datetime.combine(start, datetime.min.time())).timestamp()
        by_day = {row["day"]: row for row in summary["daily"]}
        for row in summary["daily"]:
            row["blocked"] = 0
        for (created,) in conn.execute(
            "SELECT created FROM desk_messages WHERE scope=? AND origin='hold' AND created>=?", (scope, midnight)
        ):
            day = str(datetime.fromtimestamp(created, tz).date())
            if day in by_day:
                by_day[day]["blocked"] += 1
        summary["blocked_today"] = summary["daily"][-1]["blocked"]
        return summary


@router.get("/stats")
def stats(request: Request, bot=Depends(get_owned_bot)):
    return bot_stats(request.app.state.manager, bot["id"])


def check_edits(expected, current, keys):
    if expected is None:
        return
    labels = {"qa": "问答题库", "sticker": "目标贴纸", "methods": "验证方式",
              "captcha_verification_days": "验证有效天数"}
    for key in keys:
        if key in expected and expected[key] != current.get(key):
            name = labels.get(key, "TGuard 连接" if key.startswith("tguard_") else "基础设置")
            raise HTTPException(409, f"{name}已在其他页面或群内更新。请保留需要的修改，重新读取设置后再保存。")


def commit_settings(database, cache, values):
    try:
        database.set_settings(values)
    except sqlite3.Error as exc:
        raise HTTPException(503, "保存失败，原设置已保留，请检查磁盘空间和写入权限") from exc
    with cache.transact():
        for key, value in values.items():
            if key == "captcha":
                publish_captcha_config(cache, value)
            elif key in TGUARD_KEYS:
                publish_tguard_setting(cache, key, value)
            else:
                cache.set(f"setting_{key}", value)


def tguard_ready(settings):
    return valid_tguard_url(settings.get("tguard_api_url")) and bool(settings.get("tguard_api_key"))


@router.get("/general")
def general(request: Request, bot=Depends(get_owned_bot)):
    with tenant(request.app.state.manager, bot["id"]) as (database, _, __):
        settings = database.get_all_settings()
        return {key: settings.get(key) for key in GENERAL_KEYS}


@router.put("/general")
def save_general(body: dict, request: Request, bot=Depends(get_owned_bot)):
    expected = body.pop("expected", None)
    if expected is not None and not isinstance(expected, dict):
        raise HTTPException(422, "原设置格式无效")
    if set(body) - GENERAL_KEYS:
        raise HTTPException(422, "Unknown or read-only setting")
    for key, value in body.items():
        if value is not None and not isinstance(value, str):
            raise HTTPException(422, "Setting values must be strings or null")
        if key == "time_zone" and value not in pytz.all_timezones_set:
            raise HTTPException(422, "Invalid time zone")
        if key == "blocked_user_reply_enabled" and value not in ("enable", "disable"):
            raise HTTPException(422, "Use enable or disable")
        if key == "default_message" and value is not None and not value.strip():
            body[key] = None
        if key in ("tguard_api_url", "tguard_api_key") and value is not None:
            body[key] = value.strip()
    if body.get("tguard_api_url") and not valid_tguard_url(body["tguard_api_url"]):
        raise HTTPException(422, "请填写完整的 TGuard HTTP 或 HTTPS 地址")
    with tenant(request.app.state.manager, bot["id"]) as (database, cache, instance), database.db_lock:
        settings = database.get_all_settings()
        keys = set(body)
        if TGUARD_KEYS & keys:
            keys.update(TGUARD_KEYS, {"tguard_ready"})
            settings["tguard_ready"] = tguard_ready(settings)
        check_edits(expected, settings, keys)
        settings.update(body)
        if (TGUARD_KEYS & keys and "tguard" in parse_captcha_config(settings.get("captcha"))["methods"]
                and not tguard_ready(settings)):
            raise HTTPException(422, "TGuard 验证正在使用中，请先停用该验证方式再清空连接信息")
        commit_settings(database, cache, body)
        if instance and "time_zone" in body:
            instance.update_self_time_zone()
        return {key: settings.get(key) for key in GENERAL_KEYS}


@router.post("/reset-spam-topic")
def reset_spam_topic(request: Request, bot=Depends(get_owned_bot)):
    with tenant(request.app.state.manager, bot["id"]) as (_, __, instance):
        if not instance:
            raise HTTPException(409, "Start the bot before resetting the spam topic")
        if not instance.group_id:
            raise HTTPException(409, '仅面板模式没有垃圾话题')
        if not instance.reset_spam_topic():
            raise HTTPException(502, "Telegram could not create the spam topic")
    return {"ok": True}


class StickerSettings(BaseModel):
    mode: Literal["any", "match"] = "any"
    file_id: str | None = None
    file_unique_id: str | None = None

    @field_validator("file_id", "file_unique_id")
    @classmethod
    def normalize_id(cls, value):
        return (value or "").strip() or None


class CaptchaBody(BaseModel):
    expected: dict | None = None
    methods: list[Literal["math", "button", "emoji", "qa", "sticker", "tguard", "slider", "turnstile"]] = []
    qa: list[dict] = Field(default_factory=list, max_length=10)
    sticker: StickerSettings = Field(default_factory=StickerSettings)
    captcha_verification_days: int = Field(default=0, ge=0, le=MAX_VERIFICATION_DAYS)


@router.get("/captcha")
def captcha(request: Request, bot=Depends(get_owned_bot)):
    with tenant(request.app.state.manager, bot["id"]) as (database, _, __):
        settings = database.get_all_settings()
        return {**parse_captcha_config(settings.get("captcha")), "tguard_ready": tguard_ready(settings),
                "captcha_verification_days": verification_days(settings.get("captcha_verification_days"))}


@router.put("/captcha")
def save_captcha(body: CaptchaBody, request: Request, bot=Depends(get_owned_bot)):
    with tenant(request.app.state.manager, bot["id"]) as (database, cache, _), database.db_lock:
        # The group menu can update the question bank or target sticker while the web form is open.
        settings = database.get_all_settings()
        changes = body.model_dump(exclude_unset=True, exclude={"expected"})
        current = parse_captcha_config(settings.get("captcha"))
        old_days = verification_days(settings.get("captcha_verification_days"))
        check_edits(body.expected, {**current, "captcha_verification_days": old_days}, changes)
        days = changes.pop("captcha_verification_days", None)
        if "sticker" in changes:
            changes["sticker"] = {**current["sticker"], **changes["sticker"]}
        try:
            config = parse_captcha_config({**current, **changes})
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Invalid captcha configuration") from exc
        if "qa" in changes and len(config["qa"]) != len(body.qa):
            raise HTTPException(422, "每道题都需要填写问题和至少一个正确答案")
        # Paused bots may have no live cache after a group change.
        connection = {f"setting_{key}": settings.get(key) for key in TGUARD_KEYS}
        for method in config["methods"]:
            if not method_configured(config, method, connection):
                detail = {"turnstile": "请先设置 TURNSTILE_SITE_KEY 和 TURNSTILE_SECRET_KEY",
                          "slider": "请配置 PUBLIC_BASE_URL 的 HTTPS 地址", "qa": "请至少添加一道问答题", "sticker": "请先设置目标贴纸的两个 ID",
                          "tguard": "请先在基础与欢迎语中保存 TGuard 地址和密钥"}
                raise HTTPException(422, detail.get(method, "请补全验证设置"))
        values = {}
        if changes:
            values["captcha"] = dump_captcha_config(config)
        if days is not None:
            values["captcha_verification_days"] = str(days)
        commit_settings(database, cache, values)
        return {**config, "captcha_verification_days": old_days if days is None else days}


def permission_manager(database, cache):
    return PermissionManager(database.db_path, cache, database)


@router.get("/permissions")
def permissions(request: Request, bot=Depends(get_owned_bot)):
    with tenant(request.app.state.manager, bot["id"]) as (database, cache, _):
        manager = permission_manager(database, cache)
        return {"defaults": {key: manager.get_global_default_value(key) for key in PERMISSION_KEYS},
                "permission_restricted_reply_enabled": manager.get_restricted_reply_enabled_value(),
                "permission_restricted_reply_message": manager.get_restricted_reply_message()}


@router.put("/permissions")
def save_permissions(body: dict, request: Request, bot=Depends(get_owned_bot)):
    if set(body) - {"defaults", "permission_restricted_reply_enabled", "permission_restricted_reply_message"}:
        raise HTTPException(422, "Unknown permission setting")
    defaults = body.get("defaults", {})
    if not isinstance(defaults, dict) or set(defaults) - set(PERMISSION_KEYS):
        raise HTTPException(422, "Unknown permission")
    if any(value not in ("enable", "disable") for value in defaults.values()):
        raise HTTPException(422, "Use enable or disable")
    if "permission_restricted_reply_enabled" in body and body["permission_restricted_reply_enabled"] not in ("enable", "disable"):
        raise HTTPException(422, "Use enable or disable")
    if "permission_restricted_reply_message" in body and not isinstance(body["permission_restricted_reply_message"], str):
        raise HTTPException(422, "Reply message must be a string")
    with tenant(request.app.state.manager, bot["id"]) as (database, cache, _):
        manager = permission_manager(database, cache)
        for key, value in defaults.items():
            manager.set_global_default(key, value)
        if "permission_restricted_reply_enabled" in body:
            manager.set_restricted_reply_enabled(body["permission_restricted_reply_enabled"])
        if "permission_restricted_reply_message" in body:
            manager.set_restricted_reply_message(body["permission_restricted_reply_message"])
    return permissions(request, bot)


class AutoResponseBody(BaseModel):
    key: str = Field(min_length=1, max_length=1000)
    value: str = Field(min_length=1, max_length=4096)
    is_regex: bool = False
    type: Literal["text", "photo", "video", "document", "sticker"] = "text"
    start_time: str | None = None
    end_time: str | None = None

    @model_validator(mode="after")
    def validate_pattern_and_time(self):
        if self.is_regex:
            try:
                re.compile(self.key)
            except re.error as exc:
                raise ValueError("Invalid regular expression") from exc
        self.start_time = self.start_time or None
        self.end_time = self.end_time or None
        if bool(self.start_time) != bool(self.end_time):
            raise ValueError("Provide both start and end times")
        for value in (self.start_time, self.end_time):
            if value:
                if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
                    raise ValueError("Time must use HH:MM")
        return self


@router.get("/auto-responses")
def auto_responses(request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM auto_response ORDER BY id")]


@router.post("/auto-responses", status_code=201)
def create_auto_response(body: AutoResponseBody, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        values = body.model_dump()
        cursor = conn.execute("INSERT INTO auto_response(key,value,is_regex,type,start_time,end_time) VALUES(?,?,?,?,?,?)",
                              tuple(values.values()))
        return {"id": cursor.lastrowid, **values}


@router.put("/auto-responses/{response_id}")
def update_auto_response(response_id: int, body: AutoResponseBody, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        values = body.model_dump()
        result = conn.execute("UPDATE auto_response SET key=?,value=?,is_regex=?,type=?,start_time=?,end_time=? WHERE id=?",
                              (*values.values(), response_id))
        if not result.rowcount:
            raise HTTPException(404, "Auto response not found")
        return {"id": response_id, **values}


@router.delete("/auto-responses/{response_id}", status_code=204)
def delete_auto_response(response_id: int, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        conn.execute("DELETE FROM auto_response WHERE id=?", (response_id,))


class TemplateBody(BaseModel):
    content: str = Field(min_length=1, max_length=4096)


@router.get("/templates")
def templates(request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM reply_templates ORDER BY id")]


@router.post("/templates", status_code=201)
def create_template(body: TemplateBody, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        cursor = conn.execute("INSERT INTO reply_templates(content) VALUES(?)", (body.content,))
        return {"id": cursor.lastrowid, "content": body.content}


@router.put("/templates/{template_id}")
def update_template(template_id: int, body: TemplateBody, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        if not conn.execute("UPDATE reply_templates SET content=? WHERE id=?", (body.content, template_id)).rowcount:
            raise HTTPException(404, "Template not found")
        return {"id": template_id, "content": body.content}


@router.delete("/templates/{template_id}", status_code=204)
def delete_template(template_id: int, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        conn.execute("DELETE FROM reply_templates WHERE id=?", (template_id,))


class KeywordsBody(BaseModel):
    keywords: str | list[str]


@contextmanager
def keyword_detector(manager, bot_id):
    with tenant(manager, bot_id) as (_, __, instance):
        try:
            yield instance.keyword_detector if instance else manager.keyword_detector(manager.row(bot_id))
        except (OSError, ValueError, RecursionError) as exc:
            raise HTTPException(503, "垃圾词文件读写失败，请检查文件格式、磁盘空间和权限") from exc


@router.get("/spam-keywords")
def keywords(request: Request, bot=Depends(get_owned_bot)):
    with keyword_detector(request.app.state.manager, bot["id"]) as detector:
        return detector.get_all_keywords()


def change_keywords(body, request, bot, delete=False):
    values = body.keywords.splitlines() if isinstance(body.keywords, str) else body.keywords
    if len(values) > 5000:
        raise HTTPException(422, "At most 5000 keywords per request")
    with keyword_detector(request.app.state.manager, bot["id"]) as detector:
        return detector.update_keywords(values, delete=delete)[0]


@router.post("/spam-keywords")
def add_keywords(body: KeywordsBody, request: Request, bot=Depends(get_owned_bot)):
    return change_keywords(body, request, bot)


@router.delete("/spam-keywords")
def delete_keywords(body: KeywordsBody, request: Request, bot=Depends(get_owned_bot)):
    return change_keywords(body, request, bot, True)


@router.get("/visitors")
def visitors(request: Request, q: str = "", tag: str | None = None, banned: bool | None = None,
             verified: bool | None = None, page: int = Query(1, ge=1),
             page_size: int = Query(30, ge=1, le=100), bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with tenant_db(manager, bot["id"]) as conn:
        group_id = manager.row(bot["id"])["group_id"]
        conn.execute("BEGIN")
        days = conn.execute("SELECT value FROM settings WHERE key='captcha_verification_days'").fetchone()
        since = time.time() - int(days[0] or 0) * 86400 if days and int(days[0] or 0) else 0
        sql = """ FROM topics t LEFT JOIN user_stats s ON s.user_id=t.user_id
              LEFT JOIN user_tags g ON g.user_id=t.user_id
              LEFT JOIN verified_users v ON v.user_id=t.user_id AND v.verified_at>=?
              LEFT JOIN blocked_users b ON b.user_id=t.user_id WHERE t.user_id IS NOT NULL
              AND t.id=(SELECT MIN(other.id) FROM topics other WHERE other.user_id=t.user_id)"""
        params = [since]
        if tag is not None:
            sql += " AND g.tag=?"
            params.append(tag)
        if q:
            literal = q.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            if q.startswith("#"):
                sql += " AND g.tag LIKE ? ESCAPE '!'"
                params.append(f"%{literal[1:]}%")
            else:
                sql += """ AND (CAST(t.user_id AS TEXT) LIKE ? ESCAPE '!'
                           OR t.note LIKE ? ESCAPE '!' OR g.tag LIKE ? ESCAPE '!')"""
                params.extend([f"%{literal}%"] * 3)
        if banned is not None:
            sql += " AND b.user_id IS " + ("NOT NULL" if banned else "NULL")
        if verified is not None:
            sql += " AND v.user_id IS " + ("NOT NULL" if verified else "NULL")
        total = conn.execute("SELECT COUNT(*)" + sql, params).fetchone()[0]
        rows = conn.execute("""SELECT t.user_id,t.thread_id,t.note,s.first_seen,s.last_seen,
                          s.message_count,s.language,g.tag,v.verified_at,
                          (b.user_id IS NOT NULL) AS banned,(v.user_id IS NOT NULL) AS verified"""
                          + sql + " ORDER BY s.last_seen DESC, t.user_id LIMIT ? OFFSET ?",
                          (*params, page_size, (page - 1) * page_size)).fetchall()
        return {"items": [dict(r) for r in rows], "total": total, "page": page,
                "page_size": page_size, "group_id": group_id}


@router.post("/visitors/{tg_uid}/ban")
def ban_visitor(tg_uid: int, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        conn.execute("INSERT OR IGNORE INTO blocked_users(user_id) VALUES(?)", (tg_uid,))
    return {"banned": True}


@router.post("/visitors/{tg_uid}/unban")
def unban_visitor(tg_uid: int, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        conn.execute("DELETE FROM blocked_users WHERE user_id=?", (tg_uid,))
    return {"banned": False}


class VerificationBody(BaseModel):
    verified: bool


@router.post("/visitors/{tg_uid}/verify")
def verify_visitor(tg_uid: int, body: VerificationBody, request: Request, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    with tenant(manager, bot["id"]) as (database, cache, instance):
        conn = database.get_connection()
        try:
            if instance:
                captcha_manager = instance.captcha_manager
                (captcha_manager.set_user_verified if body.verified else captcha_manager.remove_user_verification)(tg_uid, conn)
            elif body.verified:
                now = time.time()
                conn.execute("INSERT INTO verified_users VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET verified_at=excluded.verified_at",
                             (tg_uid, now))
                cache.set(f"verified_{tg_uid}", {"verified_at": now}, 1800)
            else:
                conn.execute("DELETE FROM verified_users WHERE user_id=?", (tg_uid,))
                cache.delete(f"verified_{tg_uid}")
            if not instance:
                clear_cached_challenge(cache, tg_uid)
        finally:
            conn.close()
    return {"verified": body.verified}


class NoteBody(BaseModel):
    note: str = Field(max_length=2000)


@router.put("/visitors/{tg_uid}/note")
def visitor_note(tg_uid: int, body: NoteBody, request: Request, bot=Depends(get_owned_bot)):
    with tenant_db(request.app.state.manager, bot["id"]) as conn:
        if not conn.execute("UPDATE topics SET note=? WHERE user_id=?", (body.note, tg_uid)).rowcount:
            raise HTTPException(404, "Visitor not found")
    return {"note": body.note}


@router.get("/visitors/{tg_uid}/permissions")
def visitor_permissions(tg_uid: int, request: Request, bot=Depends(get_owned_bot)):
    with tenant(request.app.state.manager, bot["id"]) as (database, cache, _):
        manager = permission_manager(database, cache)
        return {key: manager.get_user_override(tg_uid, key) or "inherit" for key in PERMISSION_KEYS}


@router.put("/visitors/{tg_uid}/permissions")
def save_visitor_permissions(tg_uid: int, body: dict, request: Request, bot=Depends(get_owned_bot)):
    if set(body) - set(PERMISSION_KEYS) or any(v not in ("allow", "deny", "inherit") for v in body.values()):
        raise HTTPException(422, "Use allow, deny, or inherit for a valid permission key")
    with tenant(request.app.state.manager, bot["id"]) as (database, cache, _):
        manager = permission_manager(database, cache)
        for key, value in body.items():
            if value == "inherit":
                manager.clear_user_override(tg_uid, key)
            else:
                manager.set_user_override(tg_uid, key, value)
    return visitor_permissions(tg_uid, request, bot)


class BroadcastBody(BaseModel):
    text: str = Field(min_length=1, max_length=4096)
    group_id: int | None = Field(default=None, le=0, ge=-(2**52))
    parse_mode: Literal["HTML", "Markdown"] | None = None
    tag_filter: str | None = None


@router.post("/broadcast", status_code=202)
def broadcast(body: BroadcastBody, request: Request, bot=Depends(get_owned_bot)):
    return request.app.state.manager.broadcasts.submit(bot["id"], body.model_dump())


@router.get("/broadcast/{task_id}")
def broadcast_status(task_id: str, request: Request, bot=Depends(get_owned_bot)):
    return request.app.state.manager.broadcasts.status(bot["id"], task_id)

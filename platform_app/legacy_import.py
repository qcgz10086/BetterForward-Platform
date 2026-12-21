"""Validate and migrate a legacy SQLite snapshot before exposing a hosted bot."""

import gc
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
from fastapi import HTTPException
import pytz
from platform_app.db import connection


MAX_KEYWORDS = 2 * 1024 * 1024
REQUIRED_COLUMNS = {
    "settings": "key value",
    "topics": "id user_id thread_id note",
    "messages": "id received_id forwarded_id topic_id in_group",
    "auto_response": "id key value is_regex type start_time end_time",
    "verified_users": "user_id verified_at",
    "blocked_users": "user_id username first_name last_name blocked_at",
    "user_permission_overrides": "user_id permission_key override updated_at",
    "user_tags": "user_id tag updated_at",
    "user_stats": "user_id first_seen last_seen message_count language",
    "daily_stats": "day incoming outgoing",
    "reply_templates": "id content",
}


def validate_migrated_db(conn):
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, columns in REQUIRED_COLUMNS.items():
        present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if table not in tables or not set(columns.split()).issubset(present):
            raise ValueError(f"Incomplete table: {table}")
    settings = dict(conn.execute("SELECT key,value FROM settings"))
    if settings.get("db_version") != "20261021":
        raise ValueError("Unsupported database version")
    if settings.get("time_zone") and settings["time_zone"] not in pytz.all_timezones_set:
        raise ValueError("Unknown time zone")
    if int(settings.get("captcha_verification_days") or 0) < 0:
        raise ValueError("Invalid verification duration")


def read_keywords(raw):
    keywords = json.loads(raw)
    if not isinstance(keywords, dict) or not isinstance(keywords.get("keywords"), list) or any(
            not isinstance(word, str) for word in keywords["keywords"]):
        raise ValueError("Invalid keywords")
    return keywords


def keyword_file_bytes(raw):
    """Preserve valid UTF-8 files and normalize legacy JSON encodings for the detector."""
    try:
        read_keywords(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        # json.loads(bytes) recognizes UTF-16, UTF-32 and UTF-8 with a BOM.
        raw = json.dumps(read_keywords(raw), ensure_ascii=False, separators=(',', ':')).encode()
    if len(raw) > MAX_KEYWORDS:
        raise ValueError('Keyword file exceeds 2 MiB after conversion to UTF-8')
    return raw


def import_legacy(manager, owner_id, token, group_id, language, database_bytes, keywords_bytes=None):
    if not database_bytes.startswith(b"SQLite format 3\x00"):
        raise HTTPException(422, "Upload a valid SQLite database file")
    manager.settings.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="legacy-", dir=manager.settings.data_dir) as staging:
        staged = Path(staging) / "storage.db"
        staged.write_bytes(database_bytes)
        return import_snapshot(manager, owner_id, token, group_id, language, staged, keywords_bytes)


def import_snapshot(manager, owner_id, token, group_id, language, staged, keywords_bytes,
                    *, expected_tg_id=None, tg_api_url="", panel_only=False):
    with connection() as conn:
        owner = conn.execute("SELECT * FROM users WHERE id=? AND is_active=1", (owner_id,)).fetchone()
    if not owner:
        raise HTTPException(404, "Active owner account not found")
    keywords = None
    if keywords_bytes:
        try:
            keywords = keyword_file_bytes(keywords_bytes)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(422, "Keywords must contain a JSON keywords array of strings") from exc
    try:
        validate_snapshot(staged, expected_tg_id is not None, group_id)
    except (sqlite3.Error, TypeError, ValueError, SystemExit) as exc:
        raise HTTPException(422, "数据库格式、版本或原群信息不符合要求，无法导入") from exc

    def initialize_storage(directory):
        destination = directory / "storage.db"
        with closing(sqlite3.connect(staged)) as source, closing(sqlite3.connect(destination)) as target:
            source.backup(target)
        if keywords is not None:
            (directory / "spam_keywords.json").write_bytes(keywords)

    return manager.create_bot(dict(owner), token, language, group_id, tg_api_url,
                              initialize_storage=initialize_storage, expected_tg_id=expected_tg_id, panel_only=panel_only)


def validate_snapshot(staged, check_group=False, group_id=None):
    # The legacy engine parses its own command line at import time.
    from src.database import Database

    try:
        with closing(sqlite3.connect(staged)) as conn:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Database failed integrity check")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"topics", "settings", "auto_response"} <= tables:
                raise ValueError("Required BetterForward tables missing")
            version = conn.execute("SELECT value FROM settings WHERE key='db_version'").fetchone()
            if not version or not version[0]:
                raise ValueError("Database version missing")
            if check_group:
                group = conn.execute("SELECT value FROM settings WHERE key='platform_group_id'").fetchone()
                if int(group[0] if group else 0) != (group_id or 0):
                    raise ValueError("Group mismatch")
        Database(str(staged))
        with closing(sqlite3.connect(staged)) as conn:
            validate_migrated_db(conn)
    finally:
        # Release SQLite handles retained by the legacy migration scripts on Windows.
        if sys.platform == 'win32':
            gc.collect()

"""SQLite persistence for platform accounts and hosted bots."""

from contextlib import contextmanager
import sqlite3
import time

from platform_app.settings import Settings, get_settings


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE,
    password_hash TEXT,
    tg_user_id INTEGER UNIQUE,
    tg_username TEXT,
    tg_photo_url TEXT,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
    max_bots INTEGER NOT NULL DEFAULT 3,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    last_login_at INTEGER
);
CREATE TABLE IF NOT EXISTS invite_codes (
    code TEXT PRIMARY KEY,
    note TEXT,
    max_uses INTEGER NOT NULL DEFAULT 1,
    used_count INTEGER NOT NULL DEFAULT 0,
    expires_at INTEGER,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tenant_bots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_uid TEXT NOT NULL UNIQUE,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tg_bot_id INTEGER NOT NULL UNIQUE,
    tg_bot_username TEXT NOT NULL,
    tg_bot_name TEXT NOT NULL,
    encrypted_token TEXT NOT NULL,
    webhook_secret TEXT NOT NULL,
    group_id INTEGER,
    group_title TEXT,
    language TEXT NOT NULL DEFAULT 'zh_CN' CHECK (language IN ('zh_CN', 'en_US', 'ja_JP')),
    tg_api_url TEXT NOT NULL DEFAULT '',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending_group'
        CHECK (status IN ('pending_group', 'running', 'stopped', 'error')),
    status_message TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tenant_bots_owner ON tenant_bots(owner_id);
CREATE TABLE IF NOT EXISTS bot_ai (
    bot_id INTEGER PRIMARY KEY REFERENCES tenant_bots(id) ON DELETE CASCADE,
    config TEXT NOT NULL,
    encrypted_key TEXT,
    revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS candidate_groups (
    bot_id INTEGER NOT NULL REFERENCES tenant_bots(id) ON DELETE CASCADE,
    chat_id INTEGER NOT NULL,
    chat_title TEXT NOT NULL,
    is_forum INTEGER NOT NULL DEFAULT 0,
    can_manage_topics INTEGER NOT NULL DEFAULT 0,
    can_delete_messages INTEGER NOT NULL DEFAULT 0,
    detected_at INTEGER NOT NULL,
    PRIMARY KEY (bot_id, chat_id)
);
CREATE TABLE IF NOT EXISTS platform_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    bot_id INTEGER,
    action TEXT NOT NULL,
    detail TEXT,
    ip_address TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
"""


def get_connection(db_path=None):
    settings = get_settings()
    path = str(db_path or settings.platform_db_path)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def connection(db_path=None):
    conn = get_connection(db_path)
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize_db(settings: Settings | None = None):
    settings = settings or get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = get_connection(settings.platform_db_path)
    try:
        conn.executescript(SCHEMA)
        if 'panel_only' not in {r[1] for r in conn.execute('PRAGMA table_info(tenant_bots)')}:
            conn.execute('ALTER TABLE tenant_bots ADD COLUMN panel_only INTEGER NOT NULL DEFAULT 0')
        defaults = {
            "registration_mode": settings.default_registration_mode,
            "default_max_bots": str(settings.default_max_bots),
        }
        for key, value in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO platform_settings(key, value) VALUES (?, ?)",
                (key, value),
            )
        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count == 0 and settings.admin_init_password:
            from platform_app.security import hash_password

            conn.execute(
                """INSERT INTO users
                   (username, password_hash, display_name, role, max_bots,
                    is_active, created_at)
                   VALUES (?, ?, ?, 'admin', ?, 1, ?)""",
                (
                    settings.admin_init_username,
                    hash_password(settings.admin_init_password),
                    settings.admin_init_username,
                    settings.default_max_bots,
                    int(time.time()),
                ),
            )
        conn.commit()
    finally:
        conn.close()


def get_platform_setting(conn, key: str, default=None):
    row = conn.execute(
        "SELECT value FROM platform_settings WHERE key = ?", (key,)
    ).fetchone()
    return row[0] if row else default


def set_platform_setting(conn, key: str, value: str):
    conn.execute(
        """INSERT INTO platform_settings(key, value) VALUES (?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
        (key, str(value)),
    )

"""Hosted engine lifecycle and Telegram connectivity operations."""

from contextlib import closing, contextmanager
import gc
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid

from fastapi import HTTPException
from telebot import TeleBot

from platform_app.ai import assistant, load_ai
from platform_app.inbox import Inbox, initialize_inbox
from platform_app.db import connection
from platform_app.broadcasts import BroadcastService
from platform_app.dispatcher import MultiBotDispatcher
from platform_app.group_history import activate_group
from platform_app.security import decrypt_bot_token, encrypt_bot_token, mask_bot_token
from platform_app.settings import HTTPS_SETUP
from src.bot import TGBot, temporary_api_url
from src.database import Database
from src.utils.spam_detectors import KeywordSpamDetector


UPDATES = ["message", "edited_message", "callback_query", "my_chat_member",
           "message_reaction", "message_reaction_count"]
TOKEN_ERROR = "机器人身份验证失败，请检查 Bot Token 和 Telegram API 地址"
WEBHOOK_ERROR = "Webhook 注册或连接失败，请检查平台的公网 HTTPS 地址和 Telegram 连通性"
GROUP_ERROR = "请确认机器人已加入话题群，群组已开启话题，且机器人有管理话题和删除消息权限"
STORAGE_ERROR = "无法加载租户数据，请检查数据库文件和目录读写权限"
MASTER_CONFLICT = "平台母机器人已用于登录和通知，请使用另一个机器人进行转发"


class BotManager:
    def __init__(self, settings):
        self.settings = settings
        self.master_id = (settings.master_bot_token or "").partition(":")[0]
        self.instances = {}
        self.active_rows = {}
        self.routes = {}
        self.routes_guard = threading.Lock()
        self.locks = {}
        self.locks_guard = threading.Lock()
        self._template_guard = threading.Lock()
        self._empty_store = None
        self.refresh_routes()
        self.dispatcher = MultiBotDispatcher(self.process_update, settings.dispatcher_workers)
        self.broadcasts = BroadcastService(self)
        self.alert = None

    def lock(self, bot_id):
        with self.locks_guard:
            return self.locks.setdefault(bot_id, threading.RLock())

    def tenant_dir(self, bot_id):
        return self.settings.data_dir / "tenants" / f"bot_{int(bot_id)}"

    def storage_path(self, bot_id):
        """Only creation and import may initialize a tenant database."""
        path = self.tenant_dir(bot_id) / "storage.db"
        if not path.is_file():
            self.row(bot_id)
            raise HTTPException(503, "租户数据库缺失，请检查数据卷或恢复备份")
        return path

    def keyword_detector(self, row):
        path = self.tenant_dir(row['id']) / 'spam_keywords.json'
        if not path.is_file():
            # Before keyword files were created at registration, unbound bots had no file.
            with closing(sqlite3.connect(self.storage_path(row['id']).as_uri() + '?mode=ro', uri=True)) as db:
                marker = db.execute("SELECT 1 FROM settings WHERE key='platform_group_id'").fetchone()
            if row['group_id'] is not None or marker:
                raise HTTPException(503, '垃圾词文件缺失，请恢复 spam_keywords.json 后重试')
            with path.open('x', encoding='utf-8') as out:
                out.write('{"keywords":[]}')
        try:
            return KeywordSpamDetector(str(path), create_missing=False)
        except (OSError, ValueError, RecursionError) as exc:
            raise HTTPException(503, '垃圾词文件读取失败，请检查 UTF-8 编码、JSON 格式和文件权限') from exc

    def row(self, bot_id):
        with connection() as conn:
            row = conn.execute("SELECT * FROM tenant_bots WHERE id = ?", (bot_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Bot not found")
        return dict(row)

    def refresh_routes(self):
        with self.routes_guard, connection() as conn:
            rows = conn.execute(
                """SELECT b.* FROM tenant_bots b JOIN users u ON u.id=b.owner_id
                   WHERE u.is_active=1""").fetchall()
            self.routes = {row["bot_uid"]: dict(row) for row in rows}

    @contextmanager
    def client(self, row):
        token = decrypt_bot_token(row["encrypted_token"])
        with temporary_api_url(token, row["tg_api_url"]):
            bot = TeleBot(token, threaded=False)
            try:
                yield bot
            finally:
                bot.stop_bot()

    def public_bot(self, row):
        result = {k: v for k, v in row.items() if k not in ("encrypted_token", "webhook_secret")}
        try:
            result["token_mask"] = mask_bot_token(decrypt_bot_token(row["encrypted_token"]))
        except ValueError:
            result.update(token_mask="***", status="error",
                          status_message="无法读取机器人 Token，请检查平台主密钥或重新设置 Token")
        return result

    def set_status(self, bot_id, status, message=None):
        with connection() as conn:
            conn.execute("UPDATE tenant_bots SET status=?, status_message=?, updated_at=? WHERE id=?",
                         (status, message, int(time.time()), bot_id))
            conn.commit()
        self.refresh_routes()
        if status == "error":
            self.broadcasts.cancel(bot_id)
            if self.alert:
                self.alert(self.row(bot_id), message)

    @staticmethod
    def group_checks(client, group_id, me=None):
        chat = client.get_chat(group_id)
        member = client.get_chat_member(group_id, (me or client.get_me()).id)
        checks = {"is_forum": bool(chat.is_forum),
                  "can_manage_topics": bool(getattr(member, "can_manage_topics", False)),
                  "can_delete_messages": bool(getattr(member, "can_delete_messages", False))}
        return chat, checks

    @classmethod
    def validate_group(cls, client, group_id, me=None):
        chat, checks = cls.group_checks(client, group_id, me)
        if not all(checks.values()):
            raise HTTPException(422, GROUP_ERROR)
        return chat, checks

    @staticmethod
    def _check_quota(conn, owner_id):
        owner = conn.execute("SELECT is_active,role,max_bots FROM users WHERE id=?", (owner_id,)).fetchone()
        if not owner or not owner["is_active"]:
            raise HTTPException(403, "Account is disabled")
        if owner["role"] != "admin":
            count = conn.execute("SELECT COUNT(*) FROM tenant_bots WHERE owner_id=?", (owner_id,)).fetchone()[0]
            if count >= owner["max_bots"]:
                raise HTTPException(409, "Bot limit reached")

    def _new_store_bytes(self):
        """Cache a clean, migrated database for new tenants only."""
        with self._template_guard:
            if self._empty_store is None:
                with tempfile.TemporaryDirectory(dir=self.settings.data_dir, prefix="schema-") as staging:
                    path = Path(staging) / "empty.db"
                    snapshot = Path(staging) / "snapshot.db"
                    try:
                        Database(str(path))
                        # Include committed WAL pages on SQLite builds without serialize().
                        with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(snapshot)) as target:
                            source.backup(target)
                    finally:
                        self._release_legacy_connections()
                    self._empty_store = snapshot.read_bytes()
            return self._empty_store

    def create_bot(self, owner, token, language="zh_CN", group_id=None, tg_api_url="", *,
                   initialize_storage=None, expected_tg_id=None, panel_only=False):
        if panel_only and group_id:
            raise HTTPException(422, '请选择一种收件方式')
        if not self.settings.telegram_https_configured:
            raise HTTPException(503, HTTPS_SETUP)
        with connection() as conn:
            self._check_quota(conn, owner["id"])
        if self.master_id and token.partition(":")[0] == self.master_id:
            raise HTTPException(409, MASTER_CONFLICT)
        temporary = {"encrypted_token": encrypt_bot_token(token), "tg_api_url": tg_api_url}
        failure = TOKEN_ERROR
        try:
            with self.client(temporary) as client:
                me = client.get_me()
                failure = GROUP_ERROR
                chat = self.validate_group(client, group_id, me)[0] if group_id else None
        except Exception as exc:
            raise HTTPException(422, failure) from exc
        if str(me.id) == self.master_id:
            raise HTTPException(409, MASTER_CONFLICT)
        if expected_tg_id is not None and me.id != expected_tg_id:
            raise HTTPException(422, "Token 所属机器人与备份不一致，请填写原机器人当前的 Token")
        if initialize_storage is None:
            try:
                empty_store = self._new_store_bytes()
            except (Exception, SystemExit) as exc:
                raise HTTPException(500, "租户数据初始化失败，已取消创建") from exc
        now = int(time.time())
        with connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # A concurrent request may have used the final slot during Telegram validation.
            self._check_quota(conn, owner["id"])
            try:
                cursor = conn.execute(
                    """INSERT INTO tenant_bots(bot_uid,owner_id,tg_bot_id,tg_bot_username,
                       tg_bot_name,encrypted_token,webhook_secret,group_id,group_title,
                       language,tg_api_url,created_at,updated_at,panel_only)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (uuid.uuid4().hex, owner["id"], me.id, me.username, me.first_name,
                     temporary["encrypted_token"], secrets.token_urlsafe(32), group_id,
                     getattr(chat, "title", None), language, tg_api_url, now, now, panel_only))
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "该机器人已在本平台托管，无法重复接入或覆盖现有数据") from exc
            bot_id = cursor.lastrowid
            directory = self.tenant_dir(bot_id)
            try:
                directory.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                raise HTTPException(500, "无法创建租户目录，请检查数据卷和目录冲突") from exc
            try:
                if initialize_storage is not None:
                    initialize_storage(directory)
                else:
                    with (directory / "storage.db").open("xb") as target:
                        target.write(empty_store)
                # Pending and paused bots can be backed up before the engine first starts.
                keywords = directory / "spam_keywords.json"
                if not keywords.exists():
                    keywords.write_text('{"keywords":[]}', encoding='utf-8')
                # Make the bot visible only once all tenant files are ready.
                conn.commit()
            except (Exception, SystemExit) as exc:
                conn.rollback()
                self._remove_tenant_dir(bot_id)
                raise HTTPException(500, "租户数据初始化失败，已取消创建") from exc
        self.reload_bot(bot_id)
        return self.public_bot(self.row(bot_id))

    def restore(self):
        # Paused bots also need the current storage schema for read-only console access.
        for row in list(self.routes.values()):
            self.reload_bot(row["id"])

    def _activate(self, row):
        bot_id = row["id"]
        self.set_status(bot_id, "running" if row["group_id"] or row["panel_only"] else "pending_group")
        self.active_rows[bot_id] = row
        self.dispatcher.resume_bot(bot_id)

    def _webhook_url(self, row):
        return f"{self.settings.public_base_url}/webhook/{row['bot_uid']}"

    def reload_bot(self, bot_id):
        with self.lock(bot_id):
            self.stop_bot(bot_id)
            row = self.row(bot_id)
            # The control panel reads the selected group's history even while forwarding is paused.
            try:
                directory = self.storage_path(bot_id).parent
                detector = self.keyword_detector(row)
                initialize_inbox(directory / 'storage.db')
                activate_group(directory, row["group_id"])
            except HTTPException as exc:
                self.set_status(bot_id, "error", exc.detail)
                return
            except (OSError, sqlite3.Error, TypeError, ValueError):
                self.set_status(bot_id, "error", STORAGE_ERROR)
                return
            if not row["is_enabled"]:
                self.set_status(bot_id, "stopped")
                return
            if str(row["tg_bot_id"]) == self.master_id:
                self.set_status(bot_id, "error", MASTER_CONFLICT)
                return
            with connection() as conn:
                owner = conn.execute("SELECT is_active FROM users WHERE id=?", (row["owner_id"],)).fetchone()
            if not owner or not owner[0]:
                self.set_status(bot_id, "stopped", "机器人所属账户已停用")
                return
            if not self.settings.telegram_https_configured:
                self.set_status(bot_id, "error", HTTPS_SETUP)
                return
            failure = WEBHOOK_ERROR
            try:
                with self.client(row) as client:
                    registered = client.set_webhook(
                        url=self._webhook_url(row),
                        secret_token=row["webhook_secret"], allowed_updates=UPDATES)
                    if not registered:
                        raise ValueError("Telegram did not register the webhook")
                    if row["group_id"]:
                        failure = GROUP_ERROR
                        self.validate_group(client, row["group_id"])
                if not row["group_id"] and not row["panel_only"]:
                    self._activate(row)
                    return
                failure = "启动失败，请检查机器人命令注册和话题创建权限"
                instance = TGBot(
                    decrypt_bot_token(row["encrypted_token"]), row["group_id"] or 0,
                    str(directory / "storage.db"), language=row["language"],
                    cache_dir=str(directory / "cache"),
                    keyword_detector=detector,
                    tg_api_url=row["tg_api_url"], mode="webhook", dispatcher=self.dispatcher,
                    bot_id=bot_id, skip_startup_notify=True)
                instance.admin_handler.hosted_broadcast = self.broadcasts.submit_from_chat
                instance.message_handler.inbox = Inbox(instance, row, self.settings.public_base_url)
                instance.captcha_manager.web_challenge = instance.message_handler.inbox.challenge
                # Web challenges must not outlive the in-memory messages awaiting replay.
                for method in ('slider', 'turnstile'):
                    instance.cache.set(f'captcha_revision_{method}', secrets.token_bytes(16))
                config, encrypted_key, _ = load_ai(bot_id)
                instance.message_handler.ai = assistant(config, encrypted_key)
                self.instances[bot_id] = instance
                self._activate(row)
            except (Exception, SystemExit) as exc:
                if getattr(exc, "error_code", None) == 401:
                    failure = TOKEN_ERROR
                elif isinstance(exc, (sqlite3.Error, SystemExit)):
                    failure = STORAGE_ERROR
                self.set_status(bot_id, "error", failure)

    def stop_bot(self, bot_id):
        self.broadcasts.cancel(bot_id)
        self.dispatcher.pause_bot(bot_id)
        self.active_rows.pop(bot_id, None)
        instance = self.instances.pop(bot_id, None)
        if instance:
            instance.stop()

    def process_update(self, bot_id, update):
        try:
            self._process_update(bot_id, update)
        except Exception as exc:
            self.handle_telegram_error(bot_id, exc)
            raise

    def handle_telegram_error(self, bot_id, exc):
        # A 403 may concern just one visitor. Telegram reports group removals via my_chat_member.
        if getattr(exc, "error_code", None) != 401:
            return False
        self.set_status(bot_id, "error", TOKEN_ERROR)
        return True

    def _process_update(self, bot_id, update):
        # A route refresh may publish a pause or new group while the old queue drains.
        row = self.active_rows.get(bot_id)
        if row is None:
            return
        if update.my_chat_member:
            self.capture_group(row, update)
            return
        message = update.message
        if not row["group_id"] and message and message.chat.type == "supergroup":
            command = (message.text or "").strip().lower()
            if command in ("/bind", f"/bind@{row['tg_bot_username'].lower()}"):
                with self.client(row) as client:
                    chat, checks = self.validate_group(client, message.chat.id)
                with connection() as conn:
                    conn.execute("INSERT OR REPLACE INTO candidate_groups VALUES(?,?,?,?,?,?,?)",
                                 (bot_id, chat.id, chat.title, checks["is_forum"],
                                  checks["can_manage_topics"], checks["can_delete_messages"], int(time.time())))
                    conn.commit()
            return
        instance = self.instances.get(bot_id)
        if instance:
            instance.process_update(update)

    def capture_inactive_group(self, bot_uid, bot_id, update):
        with self.lock(bot_id):
            row = self.routes.get(bot_uid)
            if row:
                self.capture_group(row, update)

    def capture_group(self, row, update):
        change = update.my_chat_member
        if not change:
            return
        chat, member = change.chat, change.new_chat_member
        with connection() as conn:
            if (member.status not in ("administrator", "creator")
                    or chat.type != "supergroup" or not chat.is_forum):
                conn.execute("DELETE FROM candidate_groups WHERE bot_id=? AND chat_id=?",
                             (row["id"], chat.id))
            else:
                conn.execute(
                    """INSERT INTO candidate_groups VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(bot_id,chat_id) DO UPDATE SET chat_title=excluded.chat_title,
                       is_forum=excluded.is_forum,can_manage_topics=excluded.can_manage_topics,
                       can_delete_messages=excluded.can_delete_messages,detected_at=excluded.detected_at""",
                    (row["id"], chat.id, chat.title or str(chat.id), bool(chat.is_forum),
                     bool(getattr(member, "can_manage_topics", False)),
                     bool(getattr(member, "can_delete_messages", False)), int(time.time())))
            conn.commit()
        if row["is_enabled"] and chat.id == row["group_id"] and member.status in ("left", "kicked"):
            self.set_status(row["id"], "error", "机器人已被移出转发群，请重新邀请并授权")

    def check(self, bot_id):
        with self.lock(bot_id):
            return self._check_locked(bot_id)

    def _check_locked(self, bot_id):
        row = self.row(bot_id)
        if not self.settings.telegram_https_configured:
            raise HTTPException(503, HTTPS_SETUP)
        if str(row["tg_bot_id"]) == self.master_id:
            raise HTTPException(409, MASTER_CONFLICT)
        self.storage_path(bot_id)
        checks = {"token": False, "webhook": False, "is_forum": False,
                  "can_manage_topics": False, "can_delete_messages": False}
        try:
            with self.client(row) as client:
                me = client.get_me()
                checks["token"] = me.id == row["tg_bot_id"]
                info = client.get_webhook_info()
                checks["webhook"] = info.url == self._webhook_url(row)
                if row["group_id"]:
                    _, group_checks = self.group_checks(client, row["group_id"], me)
                    checks.update(group_checks)
        except Exception:
            pass
        if not row["is_enabled"]:
            self.set_status(bot_id, "stopped")
        elif not checks["token"]:
            self.set_status(bot_id, "error", TOKEN_ERROR)
        elif not checks["webhook"]:
            self.set_status(bot_id, "error", WEBHOOK_ERROR)
        elif row["group_id"] and not all(checks.values()):
            self.set_status(bot_id, "error", GROUP_ERROR)
        elif (row["group_id"] or row["panel_only"]) and bot_id not in self.instances:
            self.reload_bot(bot_id)
        else:
            self._activate(row)
        return {**self.public_bot(self.row(bot_id)), "checks": checks}

    def delete_bot(self, bot_id):
        with self.lock(bot_id):
            row = self.row(bot_id)
            # A transfer can leave a paused copy here after a new platform takes over.
            if str(row["tg_bot_id"]) != self.master_id:
                try:
                    with self.client(row) as client:
                        current_url = client.get_webhook_info().url
                        if not isinstance(current_url, str):
                            raise ValueError("Missing Webhook URL")
                        if current_url == self._webhook_url(row) and not client.delete_webhook():
                            raise ValueError("Telegram did not remove the webhook")
                except Exception as exc:
                    raise HTTPException(502, "无法核对或移除 Telegram Webhook，已保留机器人数据，请重试") from exc
            self.stop_bot(bot_id)
            try:
                self._remove_tenant_dir(bot_id)
            except OSError as exc:
                with connection() as conn:
                    conn.execute("UPDATE tenant_bots SET is_enabled=0 WHERE id=?", (bot_id,))
                    conn.commit()
                self.set_status(bot_id, "error", "租户文件被占用，请释放占用后重试删除")
                raise HTTPException(503, "租户文件清理失败，请重试删除") from exc
            with connection() as conn:
                conn.execute("DELETE FROM tenant_bots WHERE id=?", (bot_id,))
                conn.commit()
            self.refresh_routes()

    def _remove_tenant_dir(self, bot_id):
        directory = self.tenant_dir(bot_id)
        root = (self.settings.data_dir / "tenants").resolve()
        if directory.resolve() != root / directory.name:
            raise ValueError("Invalid tenant directory")
        if directory.exists():
            self._release_legacy_connections()
            shutil.rmtree(directory)

    @staticmethod
    def _release_legacy_connections():
        # The original migration scripts leave SQLite reference cycles holding Windows file handles.
        if sys.platform == "win32":
            gc.collect()

    def shutdown(self):
        self.broadcasts.shutdown()
        self.dispatcher.stop()
        self.active_rows.clear()
        for bot_id in list(self.instances):
            self.instances.pop(bot_id).stop()
        self._release_legacy_connections()

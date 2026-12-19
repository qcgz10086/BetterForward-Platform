"""Platform Telegram entry point and owner alerts."""

from concurrent.futures import ThreadPoolExecutor
import logging
import secrets
import threading
import time
from urllib.parse import quote, urlencode

import httpx
from telebot import TeleBot, types
from platform_app.db import connection, get_platform_setting, set_platform_setting
from platform_app.settings import HTTPS_SETUP

logger = logging.getLogger(__name__)
WIDGET_CACHE_SECONDS = 60


class MasterBot:
    def __init__(self, settings):
        self.settings = settings
        token = settings.telegram_login_token
        self.bot = TeleBot(token, threaded=False) if token else None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="master-bot")
        self.slots = threading.BoundedSemaphore(100)
        self.last_alerts = {}
        self._widget_lock = threading.Lock()
        self._widget_status = None
        with connection() as conn:
            self.secret = get_platform_setting(conn, "master_webhook_secret") or secrets.token_urlsafe(32)
            set_platform_setting(conn, "master_webhook_secret", self.secret)
            conn.commit()

    def widget_available(self, username):
        """Check the public login widget without sending credentials or visitor data."""
        if not self.bot or not username:
            return False
        origin = self.settings.public_base_url
        with self._widget_lock:
            cached = self._widget_status
            if cached and cached[0] == username and time.monotonic() - cached[1] < WIDGET_CACHE_SECONDS:
                return cached[2]
            try:
                response = httpx.get('https://oauth.telegram.org/embed/' + quote(username, safe=''),
                                     params={'origin': origin, 'return_to': origin + '/login',
                                             'size': 'large', 'request_access': 'write'}, timeout=3)
                available = response.status_code == 200 and '<html' in response.text.lower()
            except httpx.HTTPError:
                available = False
            self._widget_status = (username, time.monotonic(), available)
            return available

    def start(self):
        # Invite links must never point to a bot from a previous configuration.
        with connection() as conn:
            conn.execute("DELETE FROM platform_settings WHERE key='master_bot_username'")
            conn.commit()
        if not self.bot:
            if self.settings.master_bot_token:
                logger.warning(HTTPS_SETUP)
            return
        try:
            me = self.bot.get_me()
            registered = self.bot.set_webhook(url=f"{self.settings.public_base_url}/webhook/master",
                                               secret_token=self.secret, allowed_updates=["message"])
            if not registered:
                logger.error("Telegram declined the master bot webhook")
                return
            with connection() as conn:
                set_platform_setting(conn, "master_bot_username", me.username)
                conn.commit()
            if not self.bot.set_chat_menu_button(menu_button=types.MenuButtonWebApp(
                    type="web_app", text="控制台", web_app=types.WebAppInfo(self.settings.public_base_url))):
                logger.warning("Telegram declined the master bot menu button")
        except Exception:
            logger.error("Unable to configure master bot; check its token and PUBLIC_BASE_URL")

    def submit(self, update):
        if not self.bot or not self.slots.acquire(blocking=False):
            return False
        self.pool.submit(self._handle, update)
        return True

    def _handle(self, update):
        try:
            message = update.message
            if not message or message.chat.type != "private":
                return
            parts = (message.text or "").split(maxsplit=1)
            if not parts or parts[0].split("@")[0] != "/start":
                return
            url = self.settings.public_base_url
            if len(parts) == 2 and parts[1].startswith("inv_"):
                url += "/?" + urlencode({"invite": parts[1][4:]})
            keyboard = types.InlineKeyboardMarkup()
            keyboard.add(types.InlineKeyboardButton("打开托管控制台", web_app=types.WebAppInfo(url)))
            self.bot.send_message(message.chat.id,
                                  "欢迎使用 BetterForward。打开控制台，即可接入机器人、绑定话题群并管理访客。",
                                  reply_markup=keyboard)
        except Exception:
            logger.warning("Master bot could not deliver the console entry message")
        finally:
            self.slots.release()

    def notify(self, row, message):
        if not self.bot:
            return
        now = time.monotonic()
        if now - self.last_alerts.get(row["id"], -600) < 300:
            return
        self.last_alerts[row["id"]] = now
        with connection() as conn:
            owner = conn.execute("SELECT tg_user_id FROM users WHERE id=?", (row["owner_id"],)).fetchone()
        if owner and owner[0]:
            try:
                self.bot.send_message(owner[0], f"@{row['tg_bot_username']} 需要处理：{message}")
            except Exception:
                logger.warning("Unable to notify owner of hosted bot %s", row["id"])

    def shutdown(self):
        self.pool.shutdown(wait=True)
        if self.bot:
            self.bot.stop_bot()

"""Main bot class for BetterForward."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
import threading

import pytz
from diskcache import Cache
from telebot import apihelper, types, TeleBot
from telebot.handler_backends import MemoryHandlerBackend

from src.config import current_language_var, get_current_language, logger, _
from src.database import Database
from src.handlers.admin_handler import AdminHandler
from src.handlers.callback_handler import CallbackHandler
from src.handlers.command_handler import CommandHandler
from src.handlers.message_handler import MessageHandler
from src.utils.auto_response import AutoResponseManager
from src.utils.captcha import CaptchaManager
from src.utils.message_queue import MessageQueueManager
from src.utils.permissions import PermissionManager
from src.utils.reaction_ack import ReactionAck
from src.utils.spam_detector_manager import SpamDetectorManager
from src.utils.spam_detectors import KeywordSpamDetector


_API_URL_ROUTER_LOCK = threading.RLock()
_temporary_route = ContextVar("temporary_api_route", default=None)
_topic_message = ContextVar("topic_message", default=False)


class _ForumStepBackend(MemoryHandlerBackend):
    """Only General can consume a pending admin prompt in a hosted forum."""

    def get_handlers(self, handler_group_id):
        if _topic_message.get():
            return None
        return super().get_handlers(handler_group_id)


class _PerBotAPIURL:
    """Route Bot API calls by token while preserving TeleBot's global fallback URL."""

    def __init__(self, fallback):
        self.fallback = fallback
        self.routes = {}
        self.lock = threading.Lock()

    def format(self, token, method):
        override = _temporary_route.get()
        if override and override[0] == token:
            template = override[1] or self.fallback
        else:
            with self.lock:
                template = self.routes.get(token, self.fallback)
        if template is None:
            template = "https://api.telegram.org/bot{0}/{1}"
        return template.format(token, method)


def _api_url_router():
    with _API_URL_ROUTER_LOCK:
        router = apihelper.API_URL
        if not isinstance(router, _PerBotAPIURL):
            router = _PerBotAPIURL(router)
            apihelper.API_URL = router
        return router


def _api_template(base_url):
    normalized = base_url.rstrip("/")
    if "{0}" in normalized and "{1}" in normalized:
        return normalized
    return f"{normalized}/bot{{0}}/{{1}}"


@contextmanager
def temporary_api_url(token: str, base_url: str):
    """Validate a proposed endpoint without changing the live bot's route."""
    _api_url_router()
    state = _temporary_route.set((token, _api_template(base_url) if base_url else None))
    try:
        yield
    finally:
        _temporary_route.reset(state)


def _register_api_url(token: str, base_url: str):
    if base_url:
        router = _api_url_router()
        with router.lock:
            router.routes[token] = _api_template(base_url)


def _unregister_api_url(token: str):
    with _API_URL_ROUTER_LOCK:
        router = apihelper.API_URL
        if not isinstance(router, _PerBotAPIURL):
            return
        with router.lock:
            router.routes.pop(token, None)


class TGBot:
    """Main Telegram bot class."""

    def __init__(
        self,
        bot_token: str,
        group_id: str | int,
        db_path: str = "./data/storage.db",
        num_workers: int = 5,
        *,
        language: str | None = None,
        cache_dir: str | None = None,
        keywords_file: str | None = None,
        keyword_detector: KeywordSpamDetector | None = None,
        tg_api_url: str = "",
        mode: str = "polling",
        dispatcher=None,
        bot_id: int | None = None,
        skip_startup_notify: bool = False,
    ):
        """
        Initialize the bot.
        
        Args:
            bot_token: Telegram bot token
            group_id: Target group ID
            db_path: Path to SQLite database
            num_workers: Number of worker threads for message processing (default: 5)
        """
        if mode not in ("polling", "webhook"):
            raise ValueError("mode must be 'polling' or 'webhook'")
        self.language = language or get_current_language()
        self.group_id = int(group_id)
        self.db_path = db_path
        self.num_workers = num_workers
        self.mode = mode
        self.dispatcher = dispatcher
        self.bot_id = bot_id
        self.skip_startup_notify = skip_startup_notify
        self.tg_api_url = tg_api_url
        self._stopped = False

        language_token = current_language_var.set(self.language)
        try:
            self._initialize(bot_token, cache_dir, keywords_file, keyword_detector)
            if self.mode == "webhook":
                # diskcache opens a separate SQLite handle in each calling thread.
                self.cache.close()
        except (Exception, SystemExit):
            if hasattr(self, "cache"):
                self.cache.close()
            if hasattr(self, "bot"):
                self.bot.stop_bot()
            _unregister_api_url(bot_token)
            raise
        finally:
            current_language_var.reset(language_token)

    def _initialize(self, bot_token: str, cache_dir: str | None,
                    keywords_file: str | None, keyword_detector: KeywordSpamDetector | None):
        """Initialize engine components under this bot's language context."""
        logger.info(_("Starting BetterForward..."))
        self.bot = TeleBot(token=bot_token, threaded=False) if self.mode == "webhook" else (
            TeleBot(token=bot_token))
        if self.mode == "webhook":
            self.bot.next_step_backend = _ForumStepBackend()
        _register_api_url(bot_token, self.tg_api_url)

        # Initialize database
        self.database = Database(self.db_path)

        # Initialize cache
        self.cache = Cache(directory=cache_dir) if cache_dir else Cache()

        # Load settings into cache
        self.load_settings()

        # Initialize permission policy manager
        self.permission_manager = PermissionManager(self.db_path, self.cache, self.database)

        # Initialize timezone
        tz_str = self.cache.get("setting_time_zone")
        self.time_zone = pytz.timezone(tz_str) if tz_str else pytz.UTC

        # Initialize managers
        self.captcha_manager = CaptchaManager(
            self.bot, self.cache, self.group_id, self.db_path)
        self.auto_response_manager = AutoResponseManager(self.db_path, self.time_zone)

        # Initialize spam detection system
        self.spam_detector_manager = SpamDetectorManager()
        self.keyword_detector = keyword_detector or (
            KeywordSpamDetector(keywords_file=keywords_file) if keywords_file else KeywordSpamDetector())
        self.spam_detector_manager.register_detector(self.keyword_detector)

        schedule = None
        if self.mode == "webhook" and self.dispatcher is not None:
            schedule = partial(self.dispatcher.call_later, self.bot_id)
        self.reaction_ack = ReactionAck(self.bot, schedule=schedule)

        # Initialize handlers
        self.message_handler = MessageHandler(
            self.bot, self.group_id, self.db_path, self.cache,
            self.captcha_manager, self.auto_response_manager,
            spam_detector_manager=self.spam_detector_manager,
            bot_instance=self,
            permission_manager=self.permission_manager,
            reaction_ack=self.reaction_ack,
        )
        self.command_handler = CommandHandler(
            self.bot, self.group_id, self.db_path, self.cache,
            self.time_zone, self.captcha_manager,
            permission_manager=self.permission_manager,
            message_handler=self.message_handler,
            queue_stats=lambda: self.get_queue_stats(),
        )
        self.admin_handler = AdminHandler(
            self.bot, self.group_id, self.db_path, self.cache,
            self.database, self.auto_response_manager,
            spam_keyword_manager=self.keyword_detector,
            bot_instance=self,
            permission_manager=self.permission_manager
        )
        self.callback_handler = CallbackHandler(
            self.bot, self.group_id, self.admin_handler,
            self.command_handler, self.captcha_manager,
            db_path=self.db_path,
        )

        # Register handlers
        self._register_handlers()

        # Set bot commands
        self._set_bot_commands()

        if self.mode == "polling":
            self.bot.delete_webhook()

        # Check permissions
        if self.group_id:
            self.check_permission()

        if self.mode == "polling":
            self.message_queue_manager = MessageQueueManager(
                handler_func=self.message_handler.handle_message,
                num_workers=self.num_workers
            )
            logger.info(_("Message queue initialized with {} workers").format(
                self.num_workers))
        else:
            self.message_queue_manager = None

    def run(self):
        """Start long-polling. Separated from __init__ for clean shutdown."""
        if self.mode != "polling":
            raise RuntimeError("Webhook mode receives updates through process_update()")
        self.bot.infinity_polling(
            skip_pending=True,
            timeout=5,
            allowed_updates=['message', 'edited_message', 'callback_query',
                             'my_chat_member', 'message_reaction', 'message_reaction_count']
        )

    def process_update(self, update):
        """Process one webhook update with this bot's language active."""
        message = getattr(update, "message", None)
        in_topic = (getattr(getattr(message, "chat", None), "id", None) == self.group_id
                    and getattr(message, "message_thread_id", None) is not None)
        topic_token = _topic_message.set(in_topic)
        language_token = current_language_var.set(self.language)
        try:
            self.bot.process_new_updates([update])
        finally:
            current_language_var.reset(language_token)
            _topic_message.reset(topic_token)
            if self.mode == "webhook":
                self.cache.close()

    def _is_relevant_chat(self, update) -> bool:
        """Only private chats and the forwarding group are served; other groups are ignored."""
        chat = getattr(update, "chat", None)
        return chat is not None and (chat.type == "private" or chat.id == self.group_id)

    def _register_handlers(self):
        """Register all bot handlers."""
        relevant = self._is_relevant_chat
        # Edited message handler (telebot only delivers text edits unless content_types is given)
        self.bot.edited_message_handler(
            func=relevant,
            content_types=["text", "photo", "video", "document", "audio", "voice", "animation"]
        )(self.command_handler.handle_edit)

        if getattr(self, 'mode', None) == 'webhook':
            self.bot.message_handler(commands=['profile'], chat_types=['private'],
                                     func=lambda m: self.message_handler.inbox is not None)(
                lambda m: self.message_handler.inbox.personal_page(m))

        # Command handlers
        self.bot.message_handler(commands=["start", "help"], func=relevant)(
            lambda m: self.command_handler.help_command(m, self.admin_handler.menu))
        self.bot.message_handler(commands=["ban"], func=relevant)(self.command_handler.ban_user)
        self.bot.message_handler(commands=["unban"], func=relevant)(self.command_handler.unban_user)
        self.bot.message_handler(commands=["terminate"], func=relevant)(self.command_handler.handle_terminate)
        self.bot.message_handler(commands=["delete"], func=relevant)(self.command_handler.delete_message)
        self.bot.message_handler(commands=["verify"], func=relevant)(self.command_handler.handle_verify)
        self.bot.message_handler(commands=["setnote"], func=relevant)(self.command_handler.handle_setnote)
        self.bot.message_handler(commands=["getnote"], func=relevant)(self.command_handler.handle_getnote)
        self.bot.message_handler(commands=["refresh"], func=relevant)(self.command_handler.handle_refresh)
        self.bot.message_handler(commands=["allow"], func=relevant)(self.command_handler.allow_permissions)
        self.bot.message_handler(commands=["disallow"], func=relevant)(self.command_handler.disallow_permissions)
        self.bot.message_handler(commands=["permissions"], func=relevant)(self.command_handler.show_user_permissions)
        self.bot.message_handler(commands=["resetpermissions"], func=relevant)(self.command_handler.reset_user_permissions)
        self.bot.message_handler(commands=["stats"], func=relevant)(self.command_handler.handle_stats)
        self.bot.message_handler(commands=["info"], func=relevant)(self.command_handler.handle_info)
        self.bot.message_handler(commands=["r"], func=relevant)(self.command_handler.handle_template_reply)

        # Message handler (for all message types)
        self.bot.message_handler(
            func=relevant,
            content_types=["photo", "text", "sticker", "video", "document",
                           "voice", "audio", "animation", "contact"]
        )(self.push_messages)

        # Reaction handler
        self.bot.message_reaction_handler(func=relevant)(
            self.command_handler.handle_reaction)

        # Callback query handler
        self.bot.callback_query_handler(func=lambda call: True)(
            self.callback_handler.handle_callback_query)

    def _set_bot_commands(self):
        """Set bot commands for different scopes."""
        private = [types.BotCommand("help", _("Show help"))]
        if self.group_id:
            private.insert(0, types.BotCommand("delete", _("Delete a message")))
        if self.mode == "webhook":
            private.append(types.BotCommand("profile", "编辑个人主页"))
        self.bot.set_my_commands(private, scope=types.BotCommandScopeAllPrivateChats())
        if not self.group_id:
            return

        self.bot.set_my_commands([
            types.BotCommand("help", _("Show help")),
            types.BotCommand("ban", _("Ban a user")),
            types.BotCommand("unban", _("Unban a user")),
            types.BotCommand("delete", _("Delete a message")),
            types.BotCommand("terminate", _("Terminate a thread")),
            types.BotCommand("verify", _("Set verified status")),
            types.BotCommand("setnote", _("Set or clear topic note")),
            types.BotCommand("getnote", _("Show topic note")),
            types.BotCommand("refresh", _("Refresh user info")),
            types.BotCommand("allow", _("Allow user permissions")),
            types.BotCommand("disallow", _("Disallow user permissions")),
            types.BotCommand("permissions", _("Show user permissions")),
            types.BotCommand("resetpermissions", _("Reset user permission overrides")),
            types.BotCommand("stats", _("Show statistics")),
            types.BotCommand("info", _("Show user info")),
            types.BotCommand("r", _("Send a reply template")),
        ], scope=types.BotCommandScopeChat(self.group_id))

    def load_settings(self):
        """Load settings from database into cache."""
        settings = self.database.get_all_settings()
        for key, value in settings.items():
            self.cache.set(f"setting_{key}", value)

    def update_self_time_zone(self):
        """Update the timezone from cache and propagate to all handlers."""
        tz_str = self.cache.get("setting_time_zone")
        if tz_str:
            self.time_zone = pytz.timezone(tz_str)
            # Update all components that use timezone
            self.auto_response_manager.update_time_zone(self.time_zone)
            self.admin_handler.update_time_zone()
            # command_handler uses property to read from cache, no update needed

    def check_permission(self):
        """Check if bot has necessary permissions."""
        if not self.bot.get_chat(self.group_id).is_forum:
            logger.error(_("Topic function is not enabled in this group"))
            self.bot.send_message(self.group_id, _("Topic function is not enabled in this group"))

        chat_member = self.bot.get_chat_member(self.group_id, self.bot.get_me().id)
        permissions = {
            _("Manage Topics"): chat_member.can_manage_topics,
            _("Delete Messages"): chat_member.can_delete_messages
        }

        for key, value in permissions.items():
            if value is False:
                logger.error(_("Bot doesn't have {} permission").format(key))
                self.bot.send_message(self.group_id, _("Bot doesn't have {} permission").format(key))

        # Hosted bots use the review inbox instead of a Telegram spam topic.
        if self.mode == "polling":
            self._ensure_spam_topic()

        if not self.skip_startup_notify:
            self.bot.send_message(self.group_id, _("Bot started successfully"))

    def _ensure_spam_topic(self):
        """Ensure spam topic exists, create if not."""
        self._create_or_load_spam_topic()

    def _create_or_load_spam_topic(self):
        """Create or load spam topic."""
        spam_topic_id = self.database.get_setting('spam_topic')

        # If spam topic ID is not set or is None, create a new topic
        if spam_topic_id is None or spam_topic_id == 'None':
            self._create_spam_topic()
        else:
            # Load existing spam topic ID into cache
            try:
                spam_topic_id = int(spam_topic_id)
                self.cache.set("spam_topic_id", spam_topic_id)
                logger.info(_("Spam topic loaded: {}").format(spam_topic_id))
            except (ValueError, TypeError):
                logger.error(_("Invalid spam topic ID in database: {}").format(spam_topic_id))
                self._create_spam_topic()

    def _create_spam_topic(self):
        """Create a new spam topic."""
        try:
            from telebot.apihelper import create_forum_topic
            logger.info(_("Creating spam topic..."))
            topic = create_forum_topic(
                chat_id=self.group_id,
                name="🚫 Spam Messages",
                token=self.bot.token
            )
            spam_topic_id = topic["message_thread_id"]

            # Send a pin message to the spam topic (silently)
            pin_msg = self.bot.send_message(
                self.group_id,
                _("This topic is used to collect spam messages detected by keywords.\n"
                  "Messages here are automatically forwarded from users who sent spam content."),
                message_thread_id=spam_topic_id,
                disable_notification=True
            )
            try:
                self.bot.pin_chat_message(self.group_id, pin_msg.message_id)
            except apihelper.ApiTelegramException as exc:
                if self.mode != "webhook" or exc.error_code not in (400, 403):
                    raise
                logger.warning("Could not pin the notice in spam topic %s", spam_topic_id)
            # Keep the previous destination until the new topic is ready.
            self.database.set_setting('spam_topic', str(spam_topic_id))
            self.cache.set("setting_spam_topic", str(spam_topic_id))
            self.cache.set("spam_topic_id", spam_topic_id)
            logger.info(_("Spam topic created with ID: {}").format(spam_topic_id))
        except Exception as e:
            logger.error(_("Failed to create spam topic: {}").format(str(e)))
            raise

    def reset_spam_topic(self):
        """Reset spam topic by creating a new one."""
        try:
            # Keep routing to the current topic until Telegram creates its replacement.
            self._create_spam_topic()
            return True
        except Exception as e:
            logger.error(_("Failed to reset spam topic: {}").format(str(e)))
            return False

    def push_messages(self, message):
        """Push messages to the queue for processing."""
        if self.mode == "webhook":
            self.message_handler.handle_message(message)
            return
        self.message_queue_manager.put(message)

    def get_queue_stats(self) -> dict:
        """Get current message queue statistics."""
        if self.message_queue_manager is not None:
            return self.message_queue_manager.get_stats()
        if self.dispatcher is not None:
            return self.dispatcher.get_stats()
        return {
            "main_queue_size": 0,
            "processing_users_count": 0,
            "user_queues_count": 0,
            "total_queued_messages": 0,
            "workers_count": 0,
        }

    def stop(self):
        """Stop the bot and cleanup resources."""
        if self._stopped:
            return
        self._stopped = True
        logger.info(_("Stopping bot..."))
        try:
            if self.message_queue_manager is not None:
                self.message_queue_manager.stop()
            self.reaction_ack.stop()
            self.bot.stop_bot()
        finally:
            self.cache.close()
            _unregister_api_url(self.bot.token)
        logger.info(_("Bot stopped"))

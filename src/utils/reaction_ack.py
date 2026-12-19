"""Short-lived ❤ reaction that confirms a message was processed."""

import threading

from telebot.apihelper import ApiTelegramException
from telebot.types import ReactionTypeEmoji

from src.config import logger, _

ACK_EMOJI = "❤"
ACK_SECONDS = 3


class ReactionAck:
    """Set a ❤ reaction on a message and remove it again after a few seconds.

    A bot holds at most one reaction per message, so any other reaction the bot
    sets on the same message (a mirrored reaction) must call release() first;
    the pending removal is then skipped.
    """

    def __init__(self, bot, delay: float = ACK_SECONDS, *, schedule=None):
        self.bot = bot
        self.delay = delay
        self.schedule = schedule
        self._pending = {}
        self._lock = threading.Lock()

    def ack(self, chat_id: int, message_id: int) -> None:
        """React with ❤ now and schedule its removal."""
        key = (chat_id, message_id)
        token = threading.Lock()
        with token:
            with self._lock:
                previous = self._pending.get(key)
                self._pending[key] = token
            if previous is not None:
                # Finish an older Telegram request before replacing its reaction.
                with previous:
                    pass
            sent = False
            try:
                self.bot.set_message_reaction(chat_id=chat_id, message_id=message_id,
                                              reaction=[ReactionTypeEmoji(ACK_EMOJI)])
                sent = True
            except ApiTelegramException as e:
                logger.warning(_("Failed to add processed reaction to message {}: {}").format(message_id, e))
                return
            finally:
                if not sent:
                    self._discard(key, token)

        if self.schedule is not None:
            if not self.schedule(self.delay, self._clear, chat_id, message_id, token):
                self._clear(chat_id, message_id, token)
            return
        timer = threading.Timer(self.delay, self._clear, args=(chat_id, message_id, token))
        timer.daemon = True
        timer.start()

    def release(self, chat_id: int, message_id: int) -> None:
        """Order the next reaction after any in-flight heart and cancel its removal."""
        key = (chat_id, message_id)
        with self._lock:
            token = self._pending.get(key)
        if token is not None:
            with token:
                self._discard(key, token)

    def _discard(self, key, token):
        with self._lock:
            if self._pending.get(key) is token:
                del self._pending[key]

    def stop(self) -> None:
        """Prevent outstanding timers from sending requests after the bot stops."""
        with self._lock:
            self._pending.clear()

    def _clear(self, chat_id: int, message_id: int, token) -> None:
        # Only a mirror of this message needs to wait for the Telegram call.
        key = (chat_id, message_id)
        with token:
            with self._lock:
                if self._pending.get(key) is not token:
                    return
            try:
                self.bot.set_message_reaction(chat_id=chat_id, message_id=message_id, reaction=[])
            except ApiTelegramException as e:
                logger.warning(_("Failed to remove processed reaction from message {}: {}").format(message_id, e))
            finally:
                self._discard(key, token)

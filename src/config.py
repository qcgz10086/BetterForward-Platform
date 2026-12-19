"""Configuration module for BetterForward."""

import argparse
from contextvars import ContextVar
import gettext
import logging
import os
import threading

import telebot.apihelper

# Parse command-line arguments
parser = argparse.ArgumentParser(description="BetterForward - Telegram message forwarding bot")
# Token and group ID may come from the TOKEN / GROUP_ID environment variables so the
# token does not show up in the process list.
parser.add_argument("-token", type=str, default=os.environ.get("TOKEN") or None,
                    required=False, help="Telegram bot token (or env TOKEN)")
parser.add_argument("-group_id", type=str, default=os.environ.get("GROUP_ID") or None,
                    required=False, help="Group ID (or env GROUP_ID)")
parser.add_argument("-language", type=str, default="en_US", help="Language",
                    choices=["en_US", "zh_CN", "ja_JP"])
parser.add_argument("-tg_api", type=str, required=False, default="", help="Telegram API URL")
parser.add_argument("-workers", type=int, default=5,
                    help="Number of worker threads for message processing (default: 5)")
args, _unknown = parser.parse_known_args()

# Setup logging
logger = logging.getLogger()
logger.setLevel("INFO")
BASIC_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
formatter = logging.Formatter(BASIC_FORMAT, DATE_FORMAT)
chlr = logging.StreamHandler()
chlr.setFormatter(formatter)
logger.addHandler(chlr)

# Setup internationalization
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
locale_dir = os.path.join(project_root, "locale")
gettext.bindtextdomain("BetterForward", locale_dir)
gettext.textdomain("BetterForward")
_TRANSLATIONS = {}
for _lang in ("en_US", "zh_CN", "ja_JP"):
    try:
        _TRANSLATIONS[_lang] = gettext.translation(
            "BetterForward", locale_dir, languages=[_lang]).gettext
    except FileNotFoundError:
        _TRANSLATIONS[_lang] = gettext.gettext

current_language_var: ContextVar[str | None] = ContextVar(
    "current_language", default=None)


def get_current_language() -> str:
    """Return the language active for this execution context."""
    return current_language_var.get() or getattr(args, "language", "en_US") or "en_US"


def _(message: str) -> str:
    """Translate a message using the language active in this context."""
    return _TRANSLATIONS.get(get_current_language(), gettext.gettext)(message)

# Global stop flag
stop = False

# Setup custom Telegram API URL if provided
if args.tg_api != "":
    telebot.apihelper.API_URL = f"{args.tg_api}/bot{{0}}/{{1}}"


def handle_sigterm(*args):
    """Handle SIGTERM and SIGINT signals."""
    global stop
    stop = True
    raise KeyboardInterrupt()

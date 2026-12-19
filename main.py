"""
BetterForward - A Telegram bot for forwarding messages with topic support.
Entry point for the application.
"""

import signal
import threading

from src.bot import TGBot
from src.config import args, handle_sigterm, logger, _

if __name__ == "__main__":
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, handle_sigterm)
        signal.signal(signal.SIGINT, handle_sigterm)
    if not args.token or not args.group_id:
        logger.error(_("Token or group ID is empty"))
        exit(1)
    bot = TGBot(args.token, args.group_id, num_workers=args.workers)
    try:
        bot.run()
    except KeyboardInterrupt:
        logger.info(_("Exiting..."))
        bot.stop()
        exit(0)

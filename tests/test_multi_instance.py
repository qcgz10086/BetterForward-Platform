"""Regression coverage for isolated hosted-bot engine instances."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Thread

from src import config
from src.utils.permissions import join_permission_labels, permission_label
from src.bot import TGBot
from src.utils.message_queue import MessageQueueManager
from tests.helpers import make_message


def test_polling_shutdown_finishes_work_queued_before_signal(monkeypatch):
    started, release = Event(), Event()
    received = []

    def handler(message):
        if message.message_id == 1:
            started.set()
            assert release.wait(3)
        received.append(message.message_id)

    manager = MessageQueueManager(handler, num_workers=1)
    manager.put(make_message(message_id=1))
    assert started.wait(3)
    manager.put(make_message(message_id=2, chat_id=456, user_id=456))
    monkeypatch.setattr(config, "stop", True)
    waiter = Thread(target=manager.stop, daemon=True)
    waiter.start()
    release.set()
    waiter.join(timeout=3)
    assert not waiter.is_alive()
    assert received == [1, 2]
    assert not any(worker.is_alive() for worker in manager.workers)


def test_import_without_token_environment_or_known_cli_arguments():
    env = os.environ.copy()
    env.pop("TOKEN", None)
    env.pop("GROUP_ID", None)
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", "import src.bot"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


def test_language_contexts_remain_isolated_across_threads():
    def translated(language):
        token = config.current_language_var.set(language)
        try:
            return permission_label("photo"), join_permission_labels(["a", "b"])
        finally:
            config.current_language_var.reset(token)

    languages = ["zh_CN", "ja_JP"] * 20
    with ThreadPoolExecutor(max_workers=8) as pool:
        values = list(pool.map(translated, languages))

    for language, (label, joined) in zip(languages, values):
        assert label == ("图片" if language == "zh_CN" else "画像")
        assert joined == "a、b"


def test_webhook_bots_keep_database_cache_keywords_and_api_urls_separate(
    tmp_path, monkeypatch
):
    import src.bot as bot_module

    class FakeTeleBot:
        def __init__(self, token, threaded=True):
            self.token = token
            self.threaded = threaded

        def stop_bot(self):
            pass

    monkeypatch.setattr(bot_module, "TeleBot", FakeTeleBot)
    monkeypatch.setattr(TGBot, "_register_handlers", lambda self: None)
    monkeypatch.setattr(TGBot, "_set_bot_commands", lambda self: None)
    monkeypatch.setattr(TGBot, "check_permission", lambda self: None)
    monkeypatch.chdir(tmp_path)

    one = TGBot(
        "100001:token-one",
        -100001,
        db_path=str(tmp_path / "tenant-one" / "storage.db"),
        language="zh_CN",
        cache_dir=str(tmp_path / "tenant-one" / "cache"),
        keywords_file=str(tmp_path / "tenant-one" / "spam_keywords.json"),
        tg_api_url="https://api-one.example",
        mode="webhook",
        bot_id=1,
        skip_startup_notify=True,
    )
    two = TGBot(
        "100002:token-two",
        -100002,
        db_path=str(tmp_path / "tenant-two" / "storage.db"),
        language="ja_JP",
        cache_dir=str(tmp_path / "tenant-two" / "cache"),
        keywords_file=str(tmp_path / "tenant-two" / "spam_keywords.json"),
        tg_api_url="https://api-two.example",
        mode="webhook",
        bot_id=2,
        skip_startup_notify=True,
    )

    try:
        assert one.bot.threaded is False
        assert two.bot.threaded is False
        assert one.message_queue_manager is None
        assert two.message_queue_manager is None
        assert Path(one.db_path).is_file()
        assert Path(two.db_path).is_file()
        assert one.cache.directory != two.cache.directory
        assert Path(one.keyword_detector.keywords_file).is_file()
        assert Path(two.keyword_detector.keywords_file).is_file()

        one.keyword_detector.add_keyword("tenant-one-only")
        assert one.keyword_detector.get_all_keywords() == ["tenant-one-only"]
        assert two.keyword_detector.get_all_keywords() == []

        one.cache.set("tenant_marker", "one")
        assert two.cache.get("tenant_marker") is None
        assert bot_module.apihelper.API_URL.format(one.bot.token, "getMe") == (
            "https://api-one.example/bot100001:token-one/getMe")
        assert bot_module.apihelper.API_URL.format(two.bot.token, "getMe") == (
            "https://api-two.example/bot100002:token-two/getMe")
        with bot_module.temporary_api_url(one.bot.token, "https://proposed.example"):
            assert bot_module.apihelper.API_URL.format(one.bot.token, "getMe").startswith(
                "https://proposed.example/")
        assert bot_module.apihelper.API_URL.format(one.bot.token, "getMe").startswith(
            "https://api-one.example/")
    finally:
        one.stop()
        two.stop()

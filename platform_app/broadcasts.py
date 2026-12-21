"""Bounded broadcast jobs with per-bot rate limiting and progress tracking."""

from concurrent.futures import ThreadPoolExecutor
import logging
import threading
import uuid

from fastapi import HTTPException


logger = logging.getLogger(__name__)
BUSY_NOTICE = {
    "zh_CN": "暂时无法启动广播。请确认机器人正在运行，待当前广播完成后重试。",
    "ja_JP": "一斉送信を開始できません。ボットの稼働状況を確認し、現在の送信が終わってから再試行してください。",
    "en_US": "Could not start the broadcast. Check the bot status and wait for the current broadcast to finish.",
}
RESULT_NOTICE = {
    "zh_CN": "广播结束。已发送 {sent} 条，失败 {failed} 条，跳过 {skipped} 条。",
    "ja_JP": "一斉送信が終了しました。送信 {sent} 件、失敗 {failed} 件、スキップ {skipped} 件。",
    "en_US": "Broadcast finished. Sent {sent}, failed {failed}, skipped {skipped}.",
}


class BroadcastService:
    def __init__(self, manager):
        self.manager = manager
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="broadcast")
        self.jobs = {}
        self.guard = threading.Lock()
        self.cancellations = {}
        self.stopping = False

    def status(self, bot_id, task_id):
        with self.guard:
            job = self.jobs.get(task_id)
            if not job or job["bot_id"] != bot_id:
                raise HTTPException(404, "Broadcast job not found")
            return dict(job)

    def submit(self, bot_id, body):
        with self.manager.lock(bot_id):
            target = body.get("group_id")
            if target is not None and (self.manager.row(bot_id)["group_id"] or 0) != target:
                raise HTTPException(409, "转发群已变更，请刷新页面并重新确认收件人")
            return self._enqueue(bot_id, body)

    def submit_from_chat(self, instance, content_type, content):
        # Reload holds the bot lock while waiting for Telegram handlers to finish.
        # The worker checks the originating instance under that lock before sending.
        try:
            self._enqueue(instance.bot_id, {"content_type": content_type, "text": content}, instance)
            return True
        except HTTPException:
            instance.bot.send_message(instance.group_id, BUSY_NOTICE[instance.language])
            return False

    def _enqueue(self, bot_id, body, source=None):
        with self.guard:
            if self.stopping:
                raise HTTPException(503, "Broadcast service is stopping")
            current = self.manager.instances.get(bot_id)
            if (not current or (source is not None and source is not current)
                    or self.manager.row(bot_id)["status"] != "running"):
                raise HTTPException(409, "Start the bot before broadcasting")
            if bot_id in self.cancellations:
                raise HTTPException(409, "A broadcast is already running for this bot")
            if len(self.cancellations) >= 10:
                raise HTTPException(429, "Broadcast queue is full")
            while len(self.jobs) >= 500:
                completed = next((key for key, j in self.jobs.items() if j["status"] not in ("queued", "running")), None)
                if completed is None:
                    break
                self.jobs.pop(completed)
            job_id = uuid.uuid4().hex
            self.jobs[job_id] = {"task_id": job_id, "bot_id": bot_id, "status": "queued",
                                 "sent": 0, "failed": 0, "skipped": 0, "total": 0}
            cancel = self.cancellations[bot_id] = threading.Event()
            self.pool.submit(self._run, job_id, bot_id, body, cancel, source)
            return dict(self.jobs[job_id])

    def cancel(self, bot_id):
        with self.guard:
            signal = self.cancellations.get(bot_id)
            if signal:
                signal.set()

    def update(self, job_id, **values):
        with self.guard:
            self.jobs[job_id].update(values)

    def _deliver(self, bot_id, user_id, body, cancel):
        from platform_app.routers.bot_config import tenant_db

        for attempt in range(2):
            if cancel.wait(0.055):
                return "cancelled"
            with self.manager.lock(bot_id):
                instance = self.manager.instances.get(bot_id)
                if cancel.is_set() or not instance:
                    return "cancelled"
                with tenant_db(self.manager, bot_id) as conn:
                    eligible = conn.execute(
                        """SELECT 1 FROM topics t LEFT JOIN user_tags g ON g.user_id=t.user_id
                           LEFT JOIN blocked_users b ON b.user_id=t.user_id
                           WHERE t.user_id=? AND b.user_id IS NULL AND (? IS NULL OR g.tag=?)""",
                        (user_id, body.get("tag_filter") or None, body.get("tag_filter"))).fetchone()
                if not eligible:
                    return "skipped"
                try:
                    kind = body.get("content_type", "text")
                    if kind == "text":
                        instance.bot.send_message(user_id, body["text"], parse_mode=body.get("parse_mode"))
                    elif kind in ("photo", "document", "video", "sticker"):
                        getattr(instance.bot, "send_" + kind)(user_id, body["text"])
                    else:
                        return "failed"
                    return "sent"
                except Exception as exc:
                    if self.manager.handle_telegram_error(bot_id, exc):
                        return "error"
                    result = getattr(exc, "result_json", None) or {}
                    delay = (result.get("parameters") or {}).get("retry_after")
                    if attempt or not isinstance(delay, (int, float)) or delay <= 0:
                        return "failed"
            # Allow pause, reload and moderation during Telegram's rate-limit delay.
            if cancel.wait(delay):
                return "cancelled"
        return "failed"

    def _run(self, job_id, bot_id, body, cancel, source):
        from platform_app.routers.bot_config import tenant_db

        status = "cancelled"
        try:
            with self.manager.lock(bot_id):
                if cancel.is_set() or (source is not None and source is not self.manager.instances.get(bot_id)):
                    return
                with tenant_db(self.manager, bot_id) as conn:
                    sql = """SELECT DISTINCT t.user_id FROM topics t
                             LEFT JOIN user_tags g ON g.user_id=t.user_id
                             LEFT JOIN blocked_users b ON b.user_id=t.user_id
                             WHERE t.user_id IS NOT NULL AND b.user_id IS NULL"""
                    rows = conn.execute(sql + (" AND g.tag=?" if body.get("tag_filter") else ""),
                                        (body["tag_filter"],) if body.get("tag_filter") else ()).fetchall()
            self.update(job_id, total=len(rows), status="running")
            counts = {"sent": 0, "failed": 0, "skipped": 0}
            for row in rows:
                outcome = self._deliver(bot_id, row[0], body, cancel)
                if outcome == "cancelled":
                    return
                if outcome == "error":
                    self.update(job_id, failed=counts["failed"] + 1)
                    status = "error"
                    return
                counts[outcome] += 1
                self.update(job_id, **counts)
            status = "completed"
        except Exception:
            status = "error"
        finally:
            with self.guard:
                self.jobs[job_id]["status"] = status
                self.cancellations.pop(bot_id, None)
                result = dict(self.jobs[job_id])
            if source is not None and status == "completed":
                self._report_result(source, result)

    def _report_result(self, source, result):
        with self.manager.lock(source.bot_id):
            if self.manager.instances.get(source.bot_id) is not source:
                return
            try:
                source.bot.send_message(source.group_id, RESULT_NOTICE[source.language].format(**result))
            except Exception as exc:
                self.manager.handle_telegram_error(source.bot_id, exc)
                logger.warning("Failed to report broadcast result for bot %s", source.bot_id)

    def shutdown(self):
        with self.guard:
            self.stopping = True
            for cancel in self.cancellations.values():
                cancel.set()
        self.pool.shutdown(wait=True)

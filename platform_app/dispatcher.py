"""Bounded shared worker pool with FIFO execution for each bot conversation."""

from collections import OrderedDict, deque
from contextvars import copy_context
from functools import partial
import heapq
from itertools import count
import logging
import threading
import time


logger = logging.getLogger(__name__)
DELAYED = ("delayed",)


def actor_key(update):
    callback = getattr(update, "callback_query", None)
    item = (getattr(callback, "message", None) if callback else None) or next(
        (getattr(update, key, None) for key in (
            "message", "edited_message", "message_reaction", "message_reaction_count",
            "my_chat_member") if getattr(update, key, None) is not None), None)
    chat = getattr(item, "chat", None)
    if chat:
        if chat.type == "private":
            return ("private", chat.id)
        return ("group", chat.id, getattr(item, "message_thread_id", None))
    return ("actor", getattr(getattr(callback, "from_user", None), "id", 0))


class MultiBotDispatcher:
    def __init__(self, handler, num_workers=12, max_pending=10000):
        if num_workers < 1 or max_pending < 1:
            raise ValueError("Dispatcher needs at least one worker and one queue slot")
        self.handler = handler
        self.max_pending = max_pending
        lock = threading.Lock()
        self.condition = threading.Condition(lock)
        self.work_available = threading.Condition(lock)
        self.queues = {}
        self.ready = deque()
        self.active = set()
        self.blocked_bots = set()
        self.in_flight = set()
        self.recent = OrderedDict()
        self.timers = []
        self.sequence = count()
        self.pending = 0
        self.stopping = False
        self.workers = [threading.Thread(target=self._worker, name=f"dispatcher-{i}",
                                         daemon=True) for i in range(num_workers)]
        for worker in self.workers:
            worker.start()

    def enqueue(self, bot_id, update):
        key = (bot_id, actor_key(update))
        update_id = getattr(update, "update_id", None)
        identity = (bot_id, update_id) if isinstance(update_id, int) else None
        with self.condition:
            # Telegram may retry an accepted update if the response was lost.
            if identity in self.in_flight or identity in self.recent:
                return True
            if self.stopping or bot_id in self.blocked_bots or self.pending >= self.max_pending:
                return False
            if identity is not None:
                self.in_flight.add(identity)
            self._append(key, (update, identity))
        return True

    def _append(self, key, task):
        messages = self.queues.setdefault(key, deque())
        messages.append(task)
        self.pending += 1
        if len(messages) == 1 and key not in self.active:
            self.ready.append(key)
            self.work_available.notify()

    def call_later(self, bot_id, delay, callback, *args):
        """Run delayed reactions in the same worker pool and language context."""
        with self.condition:
            if self.stopping or bot_id in self.blocked_bots or len(self.timers) >= self.max_pending:
                return False
            task = partial(copy_context().run, callback, *args)
            deadline = time.monotonic() + delay
            heapq.heappush(self.timers, (deadline, next(self.sequence), bot_id, task))
            if self.timers[0][0] == deadline:
                self.work_available.notify()
            return True

    def _wait_for_work(self):
        while not self.stopping:
            delay = self.timers[0][0] - time.monotonic() if self.timers else None
            # Give due reactions a place in the ready queue even under steady traffic.
            if delay is not None and delay <= 0:
                _, _, bot_id, task = heapq.heappop(self.timers)
                self._append((bot_id, DELAYED), (task, None))
                if self.ready:
                    return
                continue
            if self.ready:
                return
            self.work_available.wait(delay)

    def _worker(self):
        while True:
            with self.condition:
                self._wait_for_work()
                if not self.ready:
                    return
                key = self.ready.popleft()
                task, identity = self.queues[key].popleft()
                self.pending -= 1
                self.active.add(key)
            try:
                if key[1] == DELAYED:
                    task()
                else:
                    self.handler(key[0], task)
            except Exception:
                logger.exception("Update processing failed for hosted bot %s", key[0])
            finally:
                with self.condition:
                    if identity is not None:
                        self.in_flight.remove(identity)
                        self.recent[identity] = None
                        if len(self.recent) > 10000:
                            self.recent.popitem(last=False)
                    self.active.remove(key)
                    if self.queues.get(key):
                        self.ready.append(key)
                    else:
                        self.queues.pop(key, None)
                    # Wake lifecycle waiters without waking every idle worker.
                    self.condition.notify_all()

    def pause_bot(self, bot_id):
        """Drain updates already acknowledged by the webhook before replacing the bot."""
        with self.condition:
            self.blocked_bots.add(bot_id)
            self.timers = [item for item in self.timers if item[2] != bot_id]
            heapq.heapify(self.timers)
            self.condition.notify_all()
            # An actor keeps its queue until the last active handler returns.
            self.condition.wait_for(lambda: not any(key[0] == bot_id for key in self.queues))

    def resume_bot(self, bot_id):
        with self.condition:
            self.blocked_bots.discard(bot_id)

    def get_stats(self):
        with self.condition:
            return {"main_queue_size": self.pending, "total_queued_messages": self.pending,
                    "processing_users_count": len(self.active),
                    "user_queues_count": len(self.queues), "workers_count": len(self.workers)}

    def stop(self):
        with self.condition:
            self.stopping = True
            self.timers.clear()
            self.work_available.notify_all()
            self.condition.notify_all()
        for worker in self.workers:
            worker.join()

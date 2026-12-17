from __future__ import annotations

import logging

from miluan.harvest import queue_store
from miluan.core.progress_store import now_iso

KEEP_DONE = 50
MAX_ATTEMPTS = 3

log = logging.getLogger("queue_recover")


def recover_queue() -> dict:
    # processing 不能留到下一轮：重置成 pending 并 attempts+1，到 3 才进 dead_letter
    stats = {"pending": 0, "reset": 0, "failed": 0, "archived": 0}
    with queue_store.hold_queue() as data:
        kept = []
        dead = data["dead_letter"]
        for message in data["messages"]:
            status = message.get("status")
            if status == "processing":
                try:
                    attempts = int(message.get("attempts") or 0) + 1
                except (TypeError, ValueError):
                    attempts = 1
                message["attempts"] = attempts
                if attempts >= MAX_ATTEMPTS:
                    message["status"] = "failed"
                    message["processed_ts"] = now_iso()
                    dead.append(message)
                    stats["failed"] += 1
                else:
                    message["status"] = "pending"
                    stats["reset"] += 1
            elif status == "pending":
                stats["pending"] += 1
            kept.append(message)

        done = [message for message in kept if message.get("status") == "done"]
        if len(done) > KEEP_DONE:
            stale = done[: len(done) - KEEP_DONE]
            stale_ids = {id(message) for message in stale}
            stats["archived"] = queue_store.archive_messages(stale)
            kept = [message for message in kept if id(message) not in stale_ids]

        data["messages"] = kept
        queue_store.write_queue(data)

    log.info("队列恢复完成：%s", stats)
    return stats

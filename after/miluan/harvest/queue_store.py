from __future__ import annotations

from miluan.core import atomic

import json
import logging
import os
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock

from miluan.core import paths
from miluan.core.progress_store import now_iso

QUEUE_PATH = paths.QUEUE_PATH
ARCHIVE_PATH = paths.QUEUE_ARCHIVE_PATH
# 锁顺序永远是 progress → queue → state，反了会和 progress_store 互相等死
QUEUE_LOCK = paths.lock_path("queue")

LOCK_WAIT_SECONDS = 10
STATUSES = {"pending", "processing", "done", "refused", "failed", "cancelled"}

log = logging.getLogger("queue")


def _blank() -> dict:
    return {"messages": [], "dead_letter": []}


def _load() -> dict:
    if not QUEUE_PATH.exists():
        return _blank()
    try:
        data = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        log.warning("queue.json 解析失败，按空队列处理")
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    for key in ("messages", "dead_letter"):
        if not isinstance(data.get(key), list):
            data[key] = []
    return data


def write_queue(data: dict) -> None:
    """调用方必须已经在 hold_queue 里，避免锁顺序乱掉。"""
    QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(QUEUE_PATH.parent), prefix=".queue-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, QUEUE_PATH)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@contextmanager
def hold_queue():
    lock = FileLock(str(QUEUE_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield _load()
    finally:
        lock.release()


def new_message(content: str, topic: str = "", reply_to: str = "", reply_ts: str = "") -> dict:
    return {
        "id": uuid.uuid4().hex[:12],
        "ts": now_iso(),
        "content": content,
        "topic": str(topic or "").strip(),
        "reply_to": str(reply_to or "").strip(),
        "reply_ts": str(reply_ts or "").strip(),
        "status": "pending",
        "attempts": 0,
        "last_decision": None,
        "last_decision_reason": None,
        "result_answer": None,
        "processed_ts": None,
    }


def enqueue(content: str, topic: str = "", reply_to: str = "", reply_ts: str = "") -> dict:
    content = str(content or "").strip()
    if not content:
        raise ValueError("content 不能为空")
    with hold_queue() as data:
        message = new_message(content, topic, reply_to, reply_ts)
        data["messages"].append(message)
        write_queue(data)
        return message


def list_queue() -> dict:
    with hold_queue() as data:
        return data


def update_status(message_id: str, status: str, **fields) -> dict | None:
    if status not in STATUSES:
        raise ValueError(f"未知状态：{status}")
    with hold_queue() as data:
        for message in data["messages"]:
            if message.get("id") != message_id:
                continue
            message["status"] = status
            message.update(fields)
            write_queue(data)
            return message
    return None


def archive_messages(messages: list[dict]) -> int:
    if not messages:
        return 0
    with ARCHIVE_PATH.open("a", encoding="utf-8") as f:
        for message in messages:
            f.write(json.dumps(message, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return len(messages)


def cancel(message_id: str) -> dict | None:
    # 只有还没回的（pending / processing）能撤回；已 done/refused/failed 的就撤不掉了
    with hold_queue() as data:
        target = None
        for message in data["messages"]:
            if message.get("id") == message_id:
                target = message
                break
        if target is None:
            return None
        if target.get("status") not in ("pending", "processing"):
            return None
        target["status"] = "cancelled"
        target["processed_ts"] = now_iso()
        target["last_decision"] = "CANCELLED"
        target["last_decision_reason"] = "养育人撤回"
        data["messages"].remove(target)
        archive_messages([target])
        write_queue(data)
        return target


def resend(message_id: str) -> dict | None:
    with hold_queue() as data:
        target = None
        for message in data["dead_letter"]:
            if message.get("id") == message_id:
                target = message
                break
        if target is None:
            return None
        data["dead_letter"].remove(target)
        target["status"] = "pending"
        target["attempts"] = 0
        target["result_answer"] = None
        target["processed_ts"] = None
        data["messages"].append(target)
        write_queue(data)
        return target

from __future__ import annotations

from miluan.core import atomic

import json
import logging
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone

from filelock import FileLock, Timeout

from miluan.core import paths

PROGRESS_PATH = paths.PROGRESS_PATH
# 锁顺序固定 progress → queue → state，反过来两条路径互等，Windows 上会一起卡死
PROGRESS_LOCK = paths.lock_path("progress")
LOCK_WAIT_SECONDS = 10

SLEEPING = "SLEEPING"
BUSY = "BUSY"
IDLE = "IDLE"
STATES = (SLEEPING, BUSY, IDLE)

DEFAULT_PROGRESS = {
    "state": SLEEPING,
    "round": 0,
    "last_wake_ts": None,
    "current_step": None,
    "partial": False,
    "paused": False,
    "interrupted": False,
    "dry_run": False,
    "step_index": 0,
    "step_total": 0,
    "step_started_ts": None,
    "last_step": None,
    # 上一轮结束时是不是已经没活可干：下一段间隔按睡着结算，还是按醒着结算
    "asleep_after_round": False,
    # 最近一次应急觅食发生在哪一轮醒来；同一场觉里只准出去抓一次
    "emergency_round_ts": None,
}

log = logging.getLogger("progress")


class ProgressBusy(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def ensure_progress_file() -> None:
    PROGRESS_PATH.parent.mkdir(parents=True, exist_ok=True)
    if PROGRESS_PATH.exists():
        return
    write_progress_unlocked(dict(DEFAULT_PROGRESS))


def read_progress_unlocked() -> dict:
    with PROGRESS_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("progress.json 顶层不是对象")
    if data.get("state") not in STATES:
        log.warning("progress.json 状态 %r 非法，按 SLEEPING 处理", data.get("state"))
        data["state"] = SLEEPING
    return data


def write_progress_unlocked(data: dict) -> None:
    # 心跳：BUSY 状态下靠它判断执行流是活着还是被杀后留下的残影
    data["updated_ts"] = now_iso()
    # 直接覆盖写，写到一半断电就是半截 JSON，下次不知道恢复到哪
    PROGRESS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(PROGRESS_PATH.parent), prefix=".progress-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, PROGRESS_PATH)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@contextmanager
def hold_progress():
    ensure_progress_file()
    lock = FileLock(str(PROGRESS_LOCK), timeout=LOCK_WAIT_SECONDS)
    try:
        lock.acquire()
    except Timeout as exc:
        raise ProgressBusy("progress.lock 被占用超过 10 秒") from exc
    try:
        data = read_progress_unlocked()
        yield data
        write_progress_unlocked(data)
    finally:
        lock.release()


def try_read_progress(timeout: float = 1.0) -> dict | None:
    ensure_progress_file()
    lock = FileLock(str(PROGRESS_LOCK), timeout=timeout)
    try:
        with lock:
            return read_progress_unlocked()
    except Timeout:
        return None


def peek_progress() -> dict | None:
    """无锁读给状态接口用：写入走 os.replace，读到的永远是完整文件。"""
    if not PROGRESS_PATH.exists():
        return None
    try:
        return read_progress_unlocked()
    except (OSError, ValueError):
        log.warning("progress.json 读取失败，状态接口按未知处理")
        return None


def flush_progress(data: dict) -> None:
    write_progress_unlocked(data)

"""对话页的「不理」记在服务端：她留的话、她接的话收起来这件事，
换台设备、清一次缓存都不该让它们重新冒出来。"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths

DISMISSED_PATH = paths.DISMISSED_PATH
LOCK_PATH = paths.lock_path("dismissed")
LOCK_WAIT_SECONDS = 10
KINDS = ("initiative", "followup")
KEEP = 500

log = logging.getLogger("dismissed")


def _empty() -> dict:
    return {"version": 1, "initiative": [], "followup": []}


def _read() -> dict:
    if not DISMISSED_PATH.exists():
        return _empty()
    try:
        data = json.loads(DISMISSED_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("dismissed.json 解析失败，按空账本处理")
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    for kind in KINDS:
        if not isinstance(data.get(kind), list):
            data[kind] = []
    return data


def _write(data: dict) -> None:
    DISMISSED_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DISMISSED_PATH.parent), prefix=".dismissed-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, DISMISSED_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


@contextmanager
def _locked():
    lock = FileLock(str(LOCK_PATH), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def seen(kind: str) -> set[str]:
    """这一类里已经被你收起来的那些时间戳。"""
    if kind not in KINDS:
        return set()
    with _locked():
        rows = [str(item).strip() for item in _read().get(kind) or []]
    return {item for item in rows if item}


def add(kind: str, ts: str) -> dict:
    stamp = str(ts or "").strip()
    if kind not in KINDS:
        return {"ok": False, "error": "不认识这一类"}
    if not stamp:
        return {"ok": False, "error": "缺少时间戳"}
    with _locked():
        data = _read()
        rows = data.get(kind) or []
        if stamp not in rows:
            rows.append(stamp)
            data[kind] = rows[-KEEP:]
            _write(data)
    log.info("收起来（%s）：%s", kind, stamp)
    return {"ok": True, "kind": kind, "ts": stamp}

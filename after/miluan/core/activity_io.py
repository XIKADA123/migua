from __future__ import annotations

from miluan.core import atomic

import json
import logging
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from miluan.core import paths

ACTIVITY_PATH = paths.ACTIVITY_PATH
CURRENT_PATH = paths.CURRENT_ROUND_PATH
ACTIVITY_LOCK = paths.lock_path("activity")

LOCK_WAIT_SECONDS = 5
LEARNED_LIMIT = 12

log = logging.getLogger("activity")


def write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def append(event: dict) -> None:
    ACTIVITY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with ACTIVITY_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


@contextmanager
def locked():
    paths.ensure_runtime()
    lock = FileLock(str(ACTIVITY_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def read_snapshot() -> dict | None:
    if not CURRENT_PATH.exists():
        return None
    try:
        data = json.loads(CURRENT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("current_round.json 读取失败，忽略")
        return None
    return data if isinstance(data, dict) else None


def elapsed_seconds(started_ts: str | None, ended_ts: str | None = None) -> float | None:
    if not started_ts:
        return None
    try:
        started = datetime.fromisoformat(str(started_ts))
        ended = datetime.fromisoformat(str(ended_ts)) if ended_ts else datetime.now().astimezone()
    except ValueError:
        return None
    if started.tzinfo is None:
        started = started.astimezone()
    if ended.tzinfo is None:
        ended = ended.astimezone()
    return max(0.0, (ended - started).total_seconds())


def samples(result: dict) -> list[dict]:
    raw = result.get("samples")
    if not isinstance(raw, list):
        return []
    picked = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        link = str(item.get("link") or "").strip()
        if not title and not link:
            continue
        picked.append(
            {
                "title": title or link,
                "source": str(item.get("source") or "").strip(),
                "link": link,
            }
        )
    return picked[:LEARNED_LIMIT]


def learned_key(item: dict) -> str:
    return str(item.get("link") or item.get("title") or "")


def merge_learned(target: list[dict], fresh: list[dict]) -> None:
    seen = {learned_key(item) for item in target}
    for item in fresh:
        key = learned_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        target.append(item)
    del target[LEARNED_LIMIT:]

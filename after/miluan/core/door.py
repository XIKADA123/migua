from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths

# 门禁只管“出门”：锁上以后不觅食、不应急出门，屋里读书、编译、吃、歇着都照旧
DOOR_PATH = paths.DOOR_PATH
DOOR_LOCK = paths.lock_path("door")
LOCK_WAIT_SECONDS = 5
MAX_NOTE_CHARS = 60

log = logging.getLogger("door")


def note() -> dict:
    if not DOOR_PATH.exists():
        return {}
    try:
        data = json.loads(DOOR_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {"note": str(data.get("note") or ""), "note_ts": str(data.get("note_ts") or "")}


def locked() -> bool:
    if not DOOR_PATH.exists():
        return False
    try:
        data = json.loads(DOOR_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("door.json 读不了，按门禁没开处理")
        return False
    return bool(data.get("locked")) if isinstance(data, dict) else False


def set_locked(value: bool, note: str | None = None) -> dict:
    """note 是附言：她醒来第一轮能看见，锁门时说一句比干锁着有用。"""
    payload = {
        "locked": bool(value),
        "updated_ts": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if note is not None:
        payload["note"] = str(note).strip()
        payload["note_ts"] = payload["updated_ts"]
    DOOR_PATH.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(DOOR_LOCK), timeout=LOCK_WAIT_SECONDS):
        fd, tmp_path = tempfile.mkstemp(dir=str(DOOR_PATH.parent), prefix=".door-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            atomic.replace(tmp_path, DOOR_PATH)
        finally:
            if Path(tmp_path).exists():
                Path(tmp_path).unlink()
    log.info("门禁已%s", "启用" if value else "取消")
    return payload

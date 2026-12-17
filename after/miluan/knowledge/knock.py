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
from miluan.core import stats_rules
from miluan.core.progress_store import now_iso
from miluan.knowledge import chat_memory
from miluan.knowledge.voice import PERSONA
from miluan.llm import llm_pool

# 敲门：她睡着时才敲，只让她睁眼回一句，不跑整轮；同一场觉十分钟只准敲一次
KNOCK_PATH = paths.KNOCK_PATH
KNOCK_LOCK = paths.lock_path("knock")
LOCK_WAIT_SECONDS = 5
COOLDOWN_SECONDS = 600
MAX_LINE_CHARS = 12

PROMPT = (
    PERSONA
    + "\n你正睡着，养育人敲了敲门。你半睁一只眼，说一句，不超过十二个字。"
    "可以不耐烦、可以问干什么，别道谢，别报幕。只输出这一句。"
)

log = logging.getLogger("knock")


def _read() -> dict:
    if not KNOCK_PATH.exists():
        return {}
    try:
        data = json.loads(KNOCK_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    KNOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(KNOCK_PATH.parent), prefix=".knock-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, KNOCK_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


def cooldown_left() -> int:
    last = _read().get("last_ts")
    if not last:
        return 0
    try:
        seen = datetime.fromisoformat(str(last))
    except ValueError:
        return 0
    if seen.tzinfo is None:
        seen = seen.astimezone()
    left = COOLDOWN_SECONDS - int((datetime.now().astimezone() - seen).total_seconds())
    return max(0, left)


def _line() -> str:
    try:
        raw = llm_pool.chat([{"role": "system", "content": PROMPT}], temperature=0.9)
    except Exception as exc:
        log.warning("敲门没叫醒：%s", exc)
        return ""
    text = " ".join(str(raw or "").split()).strip().strip("“”\"")
    if len(text) <= MAX_LINE_CHARS:
        return text
    # 宁可少说半句：先在字数上限内找句末标点，找不到才硬截并标省略
    head = text[:MAX_LINE_CHARS]
    for mark in "。！？…":
        cut = head.rfind(mark)
        if cut >= 4:
            return head[: cut + 1]
    for mark in "，、；":
        cut = head.rfind(mark)
        if cut >= 6:
            return head[:cut]
    return head


def _fatigue() -> int:
    try:
        return int((stats_rules.load_state().get("status") or {}).get("fatigue") or 0)
    except Exception:
        return 0


def knock(round_no: int = 0) -> dict:
    left = cooldown_left()
    if left > 0:
        return {"ok": False, "error": f"刚敲过，{left} 秒后再来", "seconds_left": left}
    line = _line()
    if not line:
        return {"ok": False, "error": "她没应声"}
    with FileLock(str(KNOCK_LOCK), timeout=LOCK_WAIT_SECONDS):
        _write({"last_ts": now_iso(), "line": line, "round": int(round_no or 0)})
    # 只留一句话进对话流，不算一轮：疲惫 +1、专注 −1；长睡被敲一下就会恼
    fatigue = _fatigue()
    mood = (
        {"anger": 60, "surprise": 55}
        if fatigue >= stats_rules.FATIGUE_DEEP
        else {"anger": 22, "surprise": 30}
    )
    chat_memory.append("assistant", line)
    stats_rules.record("knock", "被敲门叫醒", round_no, note=line, mood=mood)
    log.info("敲门：%s", line)
    return {"ok": True, "line": line, "seconds_left": COOLDOWN_SECONDS}


def tap(round_no: int = 0) -> dict:
    """醒着被连敲三下：不叫醒、不写对话、不进冷却，只记一笔疲惫。"""
    # 碎碎敲三下总会恼，跟疲惫无关；只是困的时候本来就更容易炸
    stats_rules.record(
        "knock",
        "被连敲三下",
        round_no,
        note="醒着时被连敲三下",
        mood={"anger": 66, "surprise": 50},
    )
    log.info("连敲三下")
    return {"ok": True}

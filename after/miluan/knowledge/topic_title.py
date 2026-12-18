from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths
from miluan.core.progress_store import now_iso
from miluan.llm import llm_pool

# 话题标题：这段往来到底在聊什么，只有她自己读得出来，所以名字也让她起
TITLES_PATH = paths.TOPIC_TITLES_PATH
TITLES_LOCK = paths.lock_path("topic_titles")
LOCK_WAIT_SECONDS = 10
MAX_ITEMS = 6
MAX_TEXT_CHARS = 1200
MAX_TITLE_CHARS = 16
_SPACE_RE = re.compile(r"\s+")
_EDGE_RE = re.compile(r"^[\s\"'“”「」『』《》【】#*·-]+|[\s\"'“”「」『』《》【】#*。！？!，,、]+$")

log = logging.getLogger("topic_title")

TITLE_PROMPT = (
    "你在给自己和养育人的往来留痕。下面是一段对话，用你自己的话给它起个名字："
    "四到十二个字，说清这段到底在聊什么，别用引号书名号，别解释，只输出这个名字。"
)


def _empty() -> dict:
    return {"version": 1, "titles": {}}


def _read() -> dict:
    if not TITLES_PATH.exists():
        return _empty()
    try:
        data = json.loads(TITLES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("topic_titles.json 读不出来，按空账本处理")
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("titles"), dict):
        return _empty()
    return data


def _write(data: dict) -> None:
    TITLES_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(TITLES_PATH.parent), prefix=".titles-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, TITLES_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


@contextmanager
def _locked():
    lock = FileLock(str(TITLES_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def _clip(value, size: int) -> str:
    return _SPACE_RE.sub(" ", str(value or "")).strip()[:size]


def _name(text: str) -> str:
    try:
        raw = llm_pool.chat(
            [
                {"role": "system", "content": TITLE_PROMPT},
                {"role": "user", "content": text},
            ],
            temperature=0.4,
        )
    except Exception as exc:
        log.warning("起名失败：%s", exc)
        return ""
    line = str(raw or "").strip().splitlines()[0] if str(raw or "").strip() else ""
    if not line or line == llm_pool.BUSY_REPLY:
        log.warning("起名没拿到结果（模型忙或回空）：%s", repr(raw)[:60])
        return ""
    line = _EDGE_RE.sub("", line).strip()
    if len(line) < 2:
        return ""
    return line[:MAX_TITLE_CHARS]


def resolve(items: list[dict]) -> dict[str, str]:
    """给还没名字的几段起名：起过的直接给，没起过的一轮最多问 MAX_ITEMS 段。"""
    wanted = []
    for item in (items or [])[:MAX_ITEMS]:
        key = str(item.get("key") or "").strip()
        text = _clip(item.get("text"), MAX_TEXT_CHARS)
        if key and text:
            wanted.append((key, text))
    if not wanted:
        return {}

    with _locked():
        cached = dict(_read().get("titles") or {})

    out = {}
    todo = []
    for key, text in wanted:
        row = cached.get(key) or {}
        # 这一段后来又说长了，名字要重起：按原文比对，不按时间
        if row.get("text") == text and row.get("title"):
            out[key] = str(row["title"])
        else:
            todo.append((key, text))

    if not todo:
        return out

    fresh = {}
    for key, text in todo:
        title = _name(text)
        if title:
            fresh[key] = {"text": text, "title": title, "ts": now_iso()}
            out[key] = title

    if fresh:
        with _locked():
            data = _read()
            data.setdefault("titles", {}).update(fresh)
            _write(data)
    return out

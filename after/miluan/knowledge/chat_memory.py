from __future__ import annotations

import json
import os
from datetime import datetime

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths

# chat.jsonl 只留最近 600 行给模型当短期上下文，chat_archive.jsonl 全量不截断，两者同一把 chat.lock
MAX_KEEP_LINES = 600
CONTEXT_TURNS = 8
LOCK_WAIT_SECONDS = 10

CHAT_LOCK = paths.lock_path("chat")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_jsonl(path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("content"):
            rows.append(row)
    return rows


def read_rows() -> list[dict]:
    return _read_jsonl(paths.CHAT_PATH)


def read_all(limit: int = 0) -> list[dict]:
    archive = paths.CHAT_ARCHIVE_PATH
    if archive.exists() and archive.stat().st_size > 0:
        rows = _read_jsonl(archive)
    else:
        rows = read_rows()
    if limit and int(limit) > 0:
        rows = rows[-int(limit):]
    return rows


def history(limit: int = 40) -> list[dict]:
    if not limit or int(limit) <= 0:
        return read_all()
    return read_all()[-int(limit):]


def context(turns: int = CONTEXT_TURNS) -> list[dict]:
    rows = read_rows()[-(turns * 2):]
    return [{"role": row.get("role", "user"), "content": row["content"]} for row in rows]


def _seed_archive(rows: list[dict]) -> None:
    path = paths.CHAT_ARCHIVE_PATH
    if path.exists() and path.stat().st_size > 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".seed.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    atomic.replace(tmp, path)


def remove(role: str, content: str) -> bool:
    """撤回自己刚写下的一句：两份账都删掉最后一条匹配的行，回看详情里也不再挂着。"""
    target = str(content or "").strip()
    if not target:
        return False
    removed = False
    with FileLock(str(CHAT_LOCK), timeout=LOCK_WAIT_SECONDS):
        for path in (paths.CHAT_PATH, paths.CHAT_ARCHIVE_PATH):
            rows = _read_jsonl(path)
            if not rows:
                continue
            hit = None
            for pos in range(len(rows) - 1, -1, -1):
                row = rows[pos]
                if row.get("role") == role and str(row.get("content") or "").strip() == target:
                    hit = pos
                    break
            if hit is None:
                continue
            rows.pop(hit)
            tmp = path.with_suffix(".tmp")
            path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("w", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            atomic.replace(tmp, path)
            removed = True
    return removed


def append(role: str, content: str, reply_to: str = "", reply_ts: str = "", topic: str = "") -> None:
    text = str(content or "").strip()
    if not text:
        return
    with FileLock(str(CHAT_LOCK), timeout=LOCK_WAIT_SECONDS):
        rows = read_rows()
        _seed_archive(rows)

        row = {"role": role, "content": text, "ts": _now()}
        if role == "user" and str(reply_to or "").strip():
            row["reply_to"] = str(reply_to).strip()
            row["reply_ts"] = str(reply_ts or "").strip()
        # 这句是我接在她哪个话题下面说的：命线据此给这一段起名，不再只看字面挑词
        if role == "user" and str(topic or "").strip():
            row["topic"] = str(topic).strip()[:60]
        paths.CHAT_ARCHIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with paths.CHAT_ARCHIVE_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

        rows.append(row)
        rows = rows[-MAX_KEEP_LINES:]
        tmp = paths.CHAT_PATH.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for item in rows:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp, paths.CHAT_PATH)

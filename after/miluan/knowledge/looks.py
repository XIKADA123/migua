from __future__ import annotations

import json

from miluan.core import paths
from miluan.core import progress_store

# 只记 key/turn_ts/毫秒，不记内容；聚合形状要和前端 gaze.js 的 gaps 一致
MAX_READ = 2000
MAX_MS = 24 * 60 * 60 * 1000


def read_rows(limit: int = MAX_READ) -> list[dict]:
    path = paths.LOOKS_PATH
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
        if isinstance(row, dict) and row.get("key"):
            rows.append(row)
    if int(limit) <= 0:
        return rows
    return rows[-max(1, min(MAX_READ, int(limit))):]


def append_look(key: str, turn_ts: str = "", ms: int = 0) -> dict:
    key = str(key or "").strip()[:120]
    if not key:
        raise ValueError("key 不能为空")
    try:
        duration = int(ms)
    except (TypeError, ValueError):
        duration = 0
    duration = max(0, min(MAX_MS, duration))
    record = {
        "ts": progress_store.now_iso(),
        "key": key,
        "turn_ts": str(turn_ts or "").strip()[:64],
        "ms": duration,
    }
    paths.LOOKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with paths.LOOKS_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def aggregate(rows: list[dict] | None = None) -> dict:
    gaps: dict[str, dict] = {}
    for row in rows if rows is not None else read_rows():
        key = str(row.get("key") or "").strip()
        if not key:
            continue
        try:
            ms = max(0, int(row.get("ms") or 0))
        except (TypeError, ValueError):
            ms = 0
        ts = str(row.get("ts") or "")
        item = gaps.setdefault(key, {"n": 0, "first": ts, "last": ts, "ms": 0})
        item["n"] += 1
        item["ms"] += ms
        if ts and (not item["first"] or ts < item["first"]):
            item["first"] = ts
        if ts and ts > item["last"]:
            item["last"] = ts
    return {"gaps": gaps}


def read_looks(all_rows: bool = False) -> dict:
    return aggregate(read_rows(0) if all_rows else read_rows())

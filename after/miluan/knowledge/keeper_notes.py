from __future__ import annotations

import json
import os

from miluan.core import paths
from miluan.core import progress_store

# 写一行追加、读时按 key 取最后一条；text 为空表示撤回，不再出现在结果里
MAX_TEXT_CHARS = 200
MAX_READ = 2000


def read_rows(limit: int = MAX_READ) -> list[dict]:
    path = paths.KEEPER_NOTES_PATH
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


def read_notes(limit: int = MAX_READ) -> list[dict]:
    latest: dict[str, dict] = {}
    for row in read_rows(limit):
        latest[str(row["key"])] = row
    notes = []
    for value in latest.values():
        text = str(value.get("text") or "").strip()
        if not text:
            continue
        notes.append(
            {
                "key": str(value.get("key")),
                "turn_ts": str(value.get("turn_ts") or ""),
                "text": text,
                "ts": str(value.get("ts") or ""),
            }
        )
    notes.sort(key=lambda item: item["ts"])
    return notes


def upsert_note(key: str, turn_ts: str = "", text: str = "") -> dict:
    key = str(key or "").strip()[:120]
    if not key:
        raise ValueError("key 不能为空")
    clean = " ".join(str(text or "").split())[:MAX_TEXT_CHARS]
    record = {
        "ts": progress_store.now_iso(),
        "key": key,
        "turn_ts": str(turn_ts or "").strip()[:64],
        "text": clean,
    }
    paths.KEEPER_NOTES_PATH.parent.mkdir(parents=True, exist_ok=True)
    with paths.KEEPER_NOTES_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return record

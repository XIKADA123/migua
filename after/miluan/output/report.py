from __future__ import annotations

from miluan.core import atomic

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

from miluan.core import paths
from miluan.core import stats_rules
from miluan.core.progress_store import now_iso

# 同一天多轮往后追加；partial 轮次不计入 totals
REPORTS_DIR = paths.REPORTS_DIR
WIKI_DIR = paths.WIKI_DIR

log = logging.getLogger("report")


def _round_changes(events: list[dict], round_no: int) -> dict:
    changes = {}
    for event in events:
        try:
            same_round = int(event.get("round") or 0) == round_no
        except (TypeError, ValueError):
            same_round = False
        if not same_round:
            continue
        for key, delta in (event.get("deltas") or {}).items():
            try:
                changes[key] = changes.get(key, 0) + int(delta)
            except (TypeError, ValueError):
                continue
    return changes


def _round_entry(summary: dict, round_no: int, partial: bool, state: dict, changes: dict, wiki_pages: int) -> dict:
    steps = {item.get("step"): item for item in summary.get("steps", [])}
    forage_step = steps.get("forage") or {}
    filter_raw = (steps.get("filter") or {}).get("raw") or {}
    compile_raw = (steps.get("compile") or {}).get("raw") or {}
    batch = summary.get("batch_fetch") or {}
    decision = summary.get("decision") or {}

    return {
        "round": round_no,
        "ts": now_iso(),
        "partial": partial,
        "forage_depth": decision.get("forage_depth"),
        "forage_entries": int(forage_step.get("count") or 0),
        "filter_candidates": int(filter_raw.get("candidates") or 0),
        "filter_submitted": bool(filter_raw.get("job_id")),
        "batch_kept": int(batch.get("kept") or 0),
        "compiled": int(compile_raw.get("compiled") or 0),
        "wiki_pages": wiki_pages,
        "stat_changes": changes,
        "decision": decision,
        "decision_fallback": bool(summary.get("decision_fallback")),
        "state": {
            "status": state.get("status") or {},
            "personality": state.get("personality") or {},
        },
    }


def _load_day(path: Path, date: str) -> dict:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("日报解析失败，按新文件重写：%s", path.name)
            data = None
        if isinstance(data, dict) and isinstance(data.get("rounds"), list):
            data["date"] = date
            return data
    return {"date": date, "generated_ts": None, "rounds": [], "totals": {}}


def _totals(rounds: list[dict], events: list[dict], date: str, wiki_pages: int) -> dict:
    counted = [item for item in rounds if not item.get("partial")]
    day_events = [event for event in events if str(event.get("ts") or "")[:10] == date]
    return {
        "rounds": len(counted),
        "partial_rounds": sum(1 for item in rounds if item.get("partial")),
        "foraged_entries": sum(int(item.get("forage_entries") or 0) for item in counted),
        "batch_kept": sum(int(item.get("batch_kept") or 0) for item in counted),
        "compiled_pages": sum(int(item.get("compiled") or 0) for item in counted),
        "wiki_pages": wiki_pages,
        "events": len(day_events),
    }


def _write_json_atomic(path: Path, data: dict) -> None:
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


def write_report(summary: dict, round_no: int, partial: bool = False) -> Path:
    today = datetime.now().astimezone()
    date = today.strftime("%Y-%m-%d")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORTS_DIR / f"{date}.json"

    state = stats_rules.load_state()
    events = stats_rules.read_events()
    wiki_pages = len(list(WIKI_DIR.glob("*.md")))
    entry = _round_entry(summary, round_no, partial, state, _round_changes(events, round_no), wiki_pages)

    data = _load_day(path, date)
    data["rounds"] = [item for item in data["rounds"] if item.get("round") != round_no]
    data["rounds"].append(entry)
    data["generated_ts"] = now_iso()
    data["totals"] = _totals(data["rounds"], events, date, wiki_pages)
    _write_json_atomic(path, data)
    log.info("日报已更新：%s（第 %d 轮）", path.name, round_no)
    return path

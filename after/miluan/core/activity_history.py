from __future__ import annotations

import json

from miluan.core import activity_io as store


def read_events() -> list[dict]:
    if not store.ACTIVITY_PATH.exists():
        return []
    rows = []
    for line in store.ACTIVITY_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            # 进程被杀时最后一行可能只写了一半，跳过即可
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def round_records() -> dict[int, dict]:
    records: dict[int, dict] = {}
    for row in read_events():
        try:
            round_no = int(row.get("round") or 0)
        except (TypeError, ValueError):
            continue
        if round_no <= 0:
            continue
        record = records.setdefault(
            round_no,
            {
                "round": round_no,
                "dry_run": bool(row.get("dry_run")),
                "status": "unknown",
                "started_ts": None,
                "ended_ts": None,
                "partial": False,
                "report": None,
                "error": None,
                "decision": {},
                "steps": [],
                "learned": [],
            },
        )
        event = row.get("event")
        if event == "round_start":
            record["dry_run"] = bool(row.get("dry_run"))
            record["started_ts"] = row.get("ts")
            record["decision"] = row.get("decision") or {}
            record["status"] = "running"
        elif event == "decision":
            record["decision"] = row.get("decision") or {}
        elif event == "step_start":
            record["steps"].append(
                {
                    "name": row.get("step"),
                    "status": "running",
                    "detail": row.get("detail") or "",
                    "started_ts": row.get("ts"),
                    "finished_ts": None,
                    "data": {},
                }
            )
        elif event in ("step_done", "step_failed"):
            for step in reversed(record["steps"]):
                if step.get("name") == row.get("step") and step.get("status") == "running":
                    step["status"] = "done" if event == "step_done" else "failed"
                    step["detail"] = row.get("detail") or step.get("detail")
                    step["finished_ts"] = row.get("ts")
                    step["data"] = row.get("data") or {}
                    break
            data = row.get("data") if isinstance(row.get("data"), dict) else {}
            store.merge_learned(record["learned"], data.get("samples") or [])
        elif event == "round_end":
            data = row.get("data") if isinstance(row.get("data"), dict) else {}
            record["ended_ts"] = row.get("ts")
            record["partial"] = bool(data.get("partial"))
            record["report"] = data.get("report")
            record["error"] = data.get("error")
            record["status"] = "failed" if data.get("error") else "done"
    return records

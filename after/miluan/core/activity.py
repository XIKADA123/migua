from __future__ import annotations

from miluan.core import activity_history
from miluan.core import activity_io as store
from miluan.core.progress_store import now_iso

log = store.log


def begin_round(round_no: int, dry_run: bool, decision: dict | None = None) -> None:
    ts = now_iso()
    snapshot = {
        "round": int(round_no),
        "dry_run": bool(dry_run),
        "status": "running",
        "started_ts": ts,
        "updated_ts": ts,
        "current_step": None,
        "step_started_ts": None,
        "steps": [],
        "learned": [],
        "decision": decision or {},
        "partial": False,
        "report": None,
        "error": None,
    }
    event = {
        "ts": ts,
        "round": snapshot["round"],
        "dry_run": snapshot["dry_run"],
        "event": "round_start",
        "detail": f"第 {snapshot['round']} 轮开始",
        "decision": decision or {},
    }
    with store.locked():
        store.append(event)
        store.write_json_atomic(store.CURRENT_PATH, snapshot)


def set_decision(decision: dict | None) -> None:
    ts = now_iso()
    with store.locked():
        snapshot = store.read_snapshot()
        if snapshot is None:
            return
        snapshot["decision"] = decision or {}
        snapshot["updated_ts"] = ts
        store.write_json_atomic(store.CURRENT_PATH, snapshot)
        store.append(
            {
                "ts": ts,
                "round": snapshot.get("round"),
                "dry_run": snapshot.get("dry_run"),
                "event": "decision",
                "detail": "元决策已定",
                "decision": decision or {},
            }
        )


def step_start(name: str, detail: str = "") -> None:
    ts = now_iso()
    with store.locked():
        snapshot = store.read_snapshot()
        if snapshot is None:
            return
        snapshot["steps"].append(
            {
                "name": name,
                "status": "running",
                "detail": detail,
                "started_ts": ts,
                "finished_ts": None,
                "data": {},
            }
        )
        snapshot["current_step"] = name
        snapshot["step_started_ts"] = ts
        snapshot["updated_ts"] = ts
        store.write_json_atomic(store.CURRENT_PATH, snapshot)
        store.append(
            {
                "ts": ts,
                "round": snapshot.get("round"),
                "dry_run": snapshot.get("dry_run"),
                "event": "step_start",
                "step": name,
                "detail": detail,
            }
        )


def _finish_step(name: str, status: str, detail: str, data: dict, error: str | None = None) -> None:
    ts = now_iso()
    with store.locked():
        snapshot = store.read_snapshot()
        if snapshot is None:
            return
        step = None
        for item in reversed(snapshot.get("steps") or []):
            if item.get("name") == name and item.get("status") == "running":
                step = item
                break
        if step is not None:
            step["status"] = status
            step["detail"] = detail
            step["finished_ts"] = ts
            step["data"] = data
        snapshot["current_step"] = None
        snapshot["step_started_ts"] = None
        snapshot["updated_ts"] = ts
        if error:
            snapshot["error"] = error
        store.write_json_atomic(store.CURRENT_PATH, snapshot)

        event = {
            "ts": ts,
            "round": snapshot.get("round"),
            "dry_run": snapshot.get("dry_run"),
            "event": "step_failed" if status == "failed" else "step_done",
            "step": name,
            "detail": detail,
            "data": data,
        }
        if error:
            event["error"] = error
        store.append(event)


def step_done(name: str, result: dict) -> None:
    result = result or {}
    detail = str(result.get("detail") or "")
    raw = result.get("raw") if isinstance(result.get("raw"), dict) else {}
    fresh = store.samples(result)
    data = {
        "count": result.get("count"),
        "candidates": raw.get("candidates"),
        "kept": raw.get("kept"),
        "compiled": raw.get("compiled"),
        "submitted": bool(raw.get("job_id")),
        "samples": fresh,
        "queries": result.get("queries") or [],
    }
    _finish_step(name, "done", detail, data)

    if fresh:
        with store.locked():
            snapshot = store.read_snapshot()
            if snapshot is None:
                return
            store.merge_learned(snapshot.setdefault("learned", []), fresh)
            snapshot["updated_ts"] = now_iso()
            store.write_json_atomic(store.CURRENT_PATH, snapshot)


def step_failed(name: str, error: str) -> None:
    _finish_step(name, "failed", str(error), {}, error=str(error))


def end_round(
    partial: bool = False,
    report: str | None = None,
    error: str | None = None,
) -> None:
    ts = now_iso()
    with store.locked():
        snapshot = store.read_snapshot()
        if snapshot is None:
            return
        snapshot["status"] = "failed" if error else "done"
        snapshot["ended_ts"] = ts
        snapshot["partial"] = bool(partial)
        snapshot["report"] = report
        snapshot["current_step"] = None
        snapshot["step_started_ts"] = None
        snapshot["updated_ts"] = ts
        if error:
            snapshot["error"] = error
        store.write_json_atomic(store.CURRENT_PATH, snapshot)

        if error:
            detail = f"第 {snapshot.get('round')} 轮失败：{error}"
        elif snapshot.get("dry_run"):
            detail = f"第 {snapshot.get('round')} 轮结束（演练，不写正式记录）"
        else:
            detail = f"第 {snapshot.get('round')} 轮结束"
        store.append(
            {
                "ts": ts,
                "round": snapshot.get("round"),
                "dry_run": snapshot.get("dry_run"),
                "event": "round_end",
                "detail": detail,
                "data": {
                    "partial": snapshot["partial"],
                    "report": snapshot.get("report"),
                    "error": error,
                },
            }
        )


def current_snapshot() -> dict | None:
    snapshot = store.read_snapshot()
    if snapshot is None:
        return None
    snapshot["elapsed_seconds"] = store.elapsed_seconds(
        snapshot.get("started_ts"), snapshot.get("ended_ts")
    )
    return snapshot


def recent(limit_rounds: int = 8) -> dict:
    records = activity_history.round_records()
    ordered = [records[key] for key in sorted(records, reverse=True)]
    return {
        "total": len(records),
        "rounds": ordered[: max(1, int(limit_rounds))],
    }

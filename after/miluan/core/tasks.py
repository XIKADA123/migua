from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths
from miluan.core.progress_store import now_iso

TASKS_PATH = paths.TASKS_PATH
TASKS_LOCK = paths.lock_path("tasks")
LOCK_WAIT_SECONDS = 10

STAGE_QUEUED = "queued"
# stage 单行道：queued → reading → ready_compile → done；取正文失败退回 queued，连续失败才 failed
STAGE_READING = "reading"
STAGE_READY = "ready_compile"
STAGE_DONE = "done"
STAGE_FAILED = "failed"
OPEN_STAGES = (STAGE_QUEUED, STAGE_READING)

MAX_ATTEMPTS = 3
MAX_PENDING = 40

log = logging.getLogger("tasks")


def _empty() -> dict:
    return {"version": 1, "tasks": []}


def _new_id() -> str:
    # 同一毫秒批量登记时时间戳会重复，补一段随机后缀，免得多条任务共用一个 id 后互相覆盖
    return f"t_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}_{uuid.uuid4().hex[:6]}"


def _read() -> dict:
    if not TASKS_PATH.exists():
        return _empty()
    try:
        data = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("tasks.json 解析失败，按空账本处理")
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        log.warning("tasks.json 结构不对，按空账本处理")
        return _empty()
    return data


def _write(data: dict) -> None:
    TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(TASKS_PATH.parent), prefix=".tasks-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, TASKS_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


@contextmanager
def _locked():
    lock = FileLock(str(TASKS_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def load() -> list[dict]:
    with _locked():
        return list(_read().get("tasks") or [])


def open_tasks() -> list[dict]:
    return [task for task in load() if task.get("stage") in OPEN_STAGES]


def ready_tasks() -> list[dict]:
    return [task for task in load() if task.get("stage") == STAGE_READY]


def open_summary(limit: int = 6) -> list[dict]:
    """喂给元决策的简短视图，别把整段摘要塞进提示词。"""
    rows = []
    for task in open_tasks()[:limit]:
        rows.append(
            {
                "id": task.get("id"),
                "title": str(task.get("title") or "")[:60],
                "stage": task.get("stage"),
                "chunk_done": int(task.get("chunk_done") or 0),
                "chunk_total": int(task.get("chunk_total") or 0),
            }
        )
    return rows


def _norm_link(link: str) -> str:
    return str(link or "").strip()


def register_entries(
    entries: list[dict],
    skip_links: set[str] | None = None,
    dry_run: bool = False,
    force: bool = False,
    feed_id: str | None = None,
) -> list[dict]:
    """force=True 绕开 MAX_PENDING：养育人投喂的东西不跟觅食抢那 40 条待读名额。"""
    skip = {_norm_link(link) for link in (skip_links or set()) if _norm_link(link)}
    fresh = []
    with _locked():
        data = _read()
        tasks = data.setdefault("tasks", [])
        known = {_norm_link(task.get("link")) for task in tasks}
        pending = sum(1 for task in tasks if task.get("stage") in OPEN_STAGES)
        for entry in entries:
            link = _norm_link(entry.get("link"))
            if not link or link in known or link in skip:
                continue
            if pending >= MAX_PENDING and not force:
                log.info("待读任务已到上限 %d，本轮不再登记", MAX_PENDING)
                break
            task = {
                "id": _new_id(),
                "origin": "keeper" if feed_id else ("curiosity" if entry.get("found_by") == "curiosity" else "diet"),
                "source": str(entry.get("source") or ""),
                "query": str(entry.get("query") or ""),
                "why": str(entry.get("why") or ""),
                "title": str(entry.get("title") or ""),
                "link": link,
                "summary": str(entry.get("summary") or ""),
                "feed_id": str(feed_id) if feed_id else None,
                "stage": STAGE_QUEUED,
                "chunk_total": 0,
                "chunk_done": 0,
                "corpus_dir": None,
                "paused_reason": None,
                "next_intent": None,
                "attempts": 0,
                "error": None,
                "created_ts": now_iso(),
                "updated_ts": now_iso(),
            }
            tasks.append(task)
            known.add(link)
            fresh.append(task)
            pending += 1
        if fresh and not dry_run:
            _write(data)
    if dry_run and fresh:
        log.info("dry-run：将登记 %d 个任务，不写账本", len(fresh))
    return fresh


def ensure_unique_ids() -> int:
    """旧账本里同一毫秒登记的任务可能共用 id；给重复的后项换新 id，保住各自进度。"""
    with _locked():
        data = _read()
        tasks = data.get("tasks") or []
        seen = set()
        changed = 0
        for task in tasks:
            task_id = str(task.get("id") or "")
            if not task_id or task_id in seen:
                fresh = _new_id()
                while fresh in seen:
                    fresh = _new_id()
                task["id"] = fresh
                changed += 1
            seen.add(str(task.get("id")))
        if changed:
            _write(data)
            log.warning("修复 %d 条重复任务 id", changed)
        return changed


def _find(tasks: list[dict], task_id: str) -> dict | None:
    for task in tasks:
        if task.get("id") == task_id:
            return task
    return None


def update(task_id: str, **fields) -> dict | None:
    with _locked():
        data = _read()
        task = _find(data.get("tasks") or [], task_id)
        if task is None:
            return None
        task.update(fields)
        task["updated_ts"] = now_iso()
        _write(data)
        return dict(task)


def advance(task_id: str, chunks: int) -> dict | None:
    with _locked():
        data = _read()
        task = _find(data.get("tasks") or [], task_id)
        if task is None:
            return None
        total = int(task.get("chunk_total") or 0)
        done = int(task.get("chunk_done") or 0)
        done = max(0, min(total, done + max(0, int(chunks))))
        task["chunk_done"] = done
        task["updated_ts"] = now_iso()
        if total and done >= total:
            task["stage"] = STAGE_READY
            task["paused_reason"] = None
            task["next_intent"] = "compile"
        else:
            task["stage"] = STAGE_READING
            task["paused_reason"] = "budget"
            task["next_intent"] = "continue"
        _write(data)
        return dict(task)


def mark_fetch_failed(task_id: str, error: str) -> dict | None:
    with _locked():
        data = _read()
        task = _find(data.get("tasks") or [], task_id)
        if task is None:
            return None
        attempts = int(task.get("attempts") or 0) + 1
        task["attempts"] = attempts
        task["error"] = str(error)[:200]
        task["updated_ts"] = now_iso()
        if attempts >= MAX_ATTEMPTS:
            task["stage"] = STAGE_FAILED
            task["paused_reason"] = "fetch_failed"
            task["next_intent"] = None
        else:
            task["stage"] = STAGE_QUEUED
            task["paused_reason"] = "retry_later"
            task["next_intent"] = "retry"
        _write(data)
        return dict(task)


def stats() -> dict:
    tasks = load()
    counts = {}
    for task in tasks:
        stage = str(task.get("stage") or "unknown")
        counts[stage] = counts.get(stage, 0) + 1
    return {"total": len(tasks), "by_stage": counts}

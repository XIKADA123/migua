from __future__ import annotations

import logging

from miluan.core import capacity
from miluan.core import stats_rules
from miluan.core import tasks as task_store
from miluan.harvest import page

log = logging.getLogger("work")


def _budget(diet: dict, state: dict) -> tuple[int, dict]:
    """这一轮能读几块：capacity 可行集与 diet 上限取小，身体撑不住就少读。"""
    cap = capacity.evaluate(state, int(diet["work"]["chunk_chars"]))
    diet_cap = max(0, int(diet["work"]["read_chunks_per_wake"]))
    return min(diet_cap, int(cap["limits"]["read_chunks"])), cap


def _pick(tasks: list[dict], task_id: str | None, choice: str | None) -> dict | None:
    open_tasks = [task for task in tasks if task.get("stage") in task_store.OPEN_STAGES]
    if not open_tasks:
        return None
    if task_id:
        for task in open_tasks:
            if task.get("id") == task_id:
                return task
    wanted = task_store.STAGE_QUEUED if choice == "new" else task_store.STAGE_READING
    for task in open_tasks:
        if task.get("stage") == wanted:
            return task
    return open_tasks[0]


def _prepare(task: dict, diet: dict, dry_run: bool) -> dict:
    timeout = int(diet["forage"]["request_timeout_seconds"])
    chunk_chars = int(diet["work"]["chunk_chars"])
    result = page.prepare(task, timeout, chunk_chars, dry_run)
    if result.get("ok"):
        task_store.update(
            task["id"],
            stage=task_store.STAGE_READING,
            corpus_dir=result["corpus_dir"],
            chunk_total=result["chunk_total"],
            chunk_done=0,
            attempts=0,
            error=None,
            paused_reason=None,
            next_intent="continue",
        )
    elif not result.get("dry_run"):
        task_store.mark_fetch_failed(task["id"], result.get("error") or "取正文失败")
    return result


def run(diet: dict, decision: dict, round_no: int, dry_run: bool = False) -> dict:
    budget, cap = _budget(diet, stats_rules.load_state())
    wanted = decision.get("read_chunks")
    # 元决策没给字段就按可行集上限；明确给 0 表示这轮只想歇着
    chunks = budget if wanted is None else max(0, min(budget, int(wanted)))
    task = _pick(task_store.load(), decision.get("read_task_id"), decision.get("read_choice"))
    result = {
        "task_id": None,
        "title": None,
        "stage": None,
        "chunks_read": 0,
        "chunk_done": 0,
        "chunk_total": 0,
        "prepared": False,
        "paused": False,
        "paused_reason": None,
        "error": None,
        "budget": budget,
        "capacity": cap["summary"],
        # 读完要给她留短评时才用得上：这条任务是不是养育人投喂的、这一轮是否刚读完整篇
        "feed_id": None,
        "ready": False,
    }
    if task is None:
        log.info("账本里没有可推进的任务")
        return result

    result.update(
        {
            "task_id": task["id"],
            "title": task.get("title"),
            "stage": task.get("stage"),
            "chunk_done": int(task.get("chunk_done") or 0),
            "chunk_total": int(task.get("chunk_total") or 0),
            "feed_id": task.get("feed_id"),
        }
    )
    if chunks == 0:
        return result

    corpus_missing = task.get("stage") == task_store.STAGE_QUEUED or not task.get("corpus_dir")
    if corpus_missing:
        prepared = _prepare(task, diet, dry_run)
        if not prepared.get("ok"):
            result["error"] = prepared.get("error")
            result["stage"] = task_store.STAGE_QUEUED
            if prepared.get("dry_run"):
                result["paused"] = True
                result["paused_reason"] = "dry_run"
            return result
        result["prepared"] = True
        task = task_store.load()
        task = next((item for item in task if item.get("id") == result["task_id"]), None)
        if task is None:
            result["error"] = "任务在取正文后消失"
            return result

    total = int(task.get("chunk_total") or 0)
    done = int(task.get("chunk_done") or 0)
    read_count = max(0, min(chunks, max(0, total - done)))
    for offset in range(read_count):
        index = done + offset + 1
        text = page.read_chunk(task, index)
        stats_rules.record(
            "read",
            "读一段",
            round_no,
            note=f"{str(task.get('title') or '')[:40]} {index}/{total}（{len(text)} 字）",
            extra={"task_id": task["id"], "chunk": index},
        )
    if read_count:
        task = task_store.advance(task["id"], read_count)

    if task:
        result.update(
            {
                "stage": task.get("stage"),
                "chunk_done": int(task.get("chunk_done") or 0),
                "chunk_total": int(task.get("chunk_total") or 0),
                "chunks_read": read_count,
                "feed_id": task.get("feed_id"),
                "ready": task.get("stage") == task_store.STAGE_READY,
            }
        )
        if task.get("stage") == task_store.STAGE_READING:
            result["paused"] = True
            result["paused_reason"] = "budget"
    return result

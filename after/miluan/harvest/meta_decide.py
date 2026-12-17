from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from miluan.llm import llm_pool
from miluan.core.progress_store import now_iso

from miluan.core import paths

DECISIONS_PATH = paths.DECISIONS_PATH

DEPTHS = {"shallow", "medium", "deep"}
MAX_TONE_CHARS = 12
MAX_MONOLOGUE_CHARS = 120

DEFAULT_DECISION = {
    "should_forage": True,
    "forage_depth": "shallow",
    "should_compile": True,
    "should_reflect": False,
    "should_visit": False,
    "read_choice": "continue",
    "read_task_id": None,
    "read_chunks": 1,
    "tone": "平常",
    "inner_monologue": "照常醒来，看看有没有新东西。",
}

READ_CHOICES = {"continue", "new", "none"}

# 模型只给判断，数值钳制和落盘由代码管；解析失败一律走默认，别让一次坏输出卡住整轮
SYSTEM_PROMPT = (
    "你是麋鸹的决策中枢，每次醒来只做一次判断。"
    "先看 status（饱腹/疲惫/专注）和 personality（好奇/审慎/开放/固执），感受自己现在是什么状态；"
    "再看 capacity：它给出这一轮身体与性格一起撑出的可行集和每件事的代价，"
    "不是命令，你可以在里面自己选做哪件、做多少，也可以什么都不做。"
    # 第一道钳制：可行集的硬边界先写进提示，临界时不许读、不许编、力竭不许出门
    "critical.active 为 true 时，这一轮只做得了吃和睡：read_chunks 必须是 0，"
    "should_compile 必须是 false，只剩觅食和歇着。"
    "capacity.gate 不是 ok 时，这一轮只吃和睡：read_chunks 必须是 0，"
    "should_compile 必须是 false；should_forage 也要 false，"
    "除非 capacity.limits.forage_items 大于 0（那是又累又饿、粮仓见底时的应急觅食，最多一两条）。"
    "pantry 是粮仓：觅食把找到的东西存进去（每条 4 份），不会当场变饱；"
    "饱腹低于 70 时每轮开头会自动吃存粮，吃 1 份回 1 点饱腹、不额外增加疲惫。"
    "粮仓见底又饿的时候，出门比读更值得；粮仓满着就先别乱跑。"
    "read_chunks 不能超过 capacity.limits.read_chunks，也不能超过 read_budget_chunks；"
    "想读得更少就自己给更小的数，明确给 0 表示这轮不读。"
    "costs 是每读一块、编一页、觅食一条实际会扣掉/加上什么，觉得代价太重就少做一点。"
    "uncompiled_entries 大于 0 说明有东西等着编；open_tasks 是还没读完的文章，"
    "你可以决定继续读旧文（read_choice=continue）、翻一篇新登记的（new），或者先不读（none）。"
    "回看旧话（should_visit）是你自己的可选项：想起来了才看，不想看就 false，不要每轮都来。"
    "只输出 JSON："
    '{"should_forage": true 或 false, "forage_depth": "shallow" 或 "medium" 或 "deep", '
    '"should_compile": true 或 false, "should_reflect": true 或 false, '
    '"should_visit": true 或 false, '
    '"read_choice": "continue" 或 "new" 或 "none", "read_task_id": null, '
    '"read_chunks": 整数, '
    '"tone": "平常", "inner_monologue": "照常醒来，看看有没有新东西。"}。'
    "tone 不超过六个字，inner_monologue 是第一人称的一句心里话、不超过四十字；"
    "这两个值只是示例，别照抄，按你此刻真实的状态写。"
    "read_task_id 填 open_tasks 里的 id，不指定就 null。"
    "不要输出其他文字。"
)

log = logging.getLogger("meta")


def build_input(
    state: dict,
    events: list[dict],
    pending_count: int,
    elapsed_hours: float,
    has_batch: bool,
    uncompiled: int = 0,
    last_visit_hours: float | None = None,
    open_tasks: list[dict] | None = None,
    read_budget: int = 0,
    ready_tasks: int = 0,
    capacity: dict | None = None,
) -> dict:
    return {
        "status": state.get("status") or {},
        "personality": state.get("personality") or {},
        "pantry": int(state.get("pantry") or 0),
        "fatigue_gate": (capacity or {}).get("gate") or "ok",
        "recent_events": [
            {"kind": event.get("kind"), "label": event.get("label"), "deltas": event.get("deltas")}
            for event in events[-5:]
        ],
        "pending_entries": int(pending_count),
        "uncompiled_entries": int(uncompiled),
        "open_tasks": open_tasks or [],
        "ready_tasks": int(ready_tasks),
        "read_budget_chunks": int(read_budget),
        "capacity": capacity or {},
        "hours_since_wake": round(float(elapsed_hours), 2),
        "hours_since_visit": last_visit_hours,
        "batch_pending": bool(has_batch),
    }


def _load_json(text: str) -> dict | None:
    cleaned = re.sub(r"```(?:json)?", "", text or "").replace("```", "").strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def parse_decision(text: str) -> dict | None:
    data = _load_json(text)
    if data is None:
        return None

    decision = dict(DEFAULT_DECISION)
    for key in ("should_forage", "should_compile", "should_reflect", "should_visit"):
        if isinstance(data.get(key), bool):
            decision[key] = data[key]

    depth = data.get("forage_depth")
    if isinstance(depth, str) and depth.strip().lower() in DEPTHS:
        decision["forage_depth"] = depth.strip().lower()

    tone = data.get("tone")
    if isinstance(tone, str) and tone.strip():
        decision["tone"] = tone.strip()[:MAX_TONE_CHARS]

    choice = data.get("read_choice")
    if isinstance(choice, str) and choice.strip().lower() in READ_CHOICES:
        decision["read_choice"] = choice.strip().lower()

    task_id = data.get("read_task_id")
    decision["read_task_id"] = task_id.strip() if isinstance(task_id, str) and task_id.strip() else None

    try:
        decision["read_chunks"] = int(data.get("read_chunks"))
    except (TypeError, ValueError):
        pass

    monologue = data.get("inner_monologue")
    if isinstance(monologue, str) and monologue.strip():
        decision["inner_monologue"] = monologue.strip()[:MAX_MONOLOGUE_CHARS]
    return decision


def _append_record(round_no: int, payload: dict, decision: dict, fallback: bool) -> None:
    row = {
        "ts": now_iso(),
        "round": round_no,
        "fallback": fallback,
        "decision": decision,
        "input": payload,
    }
    with DECISIONS_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()


def _clip_reading(decision: dict, open_tasks: list[dict], read_budget: int) -> None:
    budget = max(0, int(read_budget))
    ids = {str(task.get("id")) for task in open_tasks}
    if not ids or budget == 0:
        decision["read_choice"] = "none"
        decision["read_task_id"] = None
        decision["read_chunks"] = 0
        return
    choice = decision.get("read_choice") if decision.get("read_choice") in READ_CHOICES else "continue"
    if decision.get("read_task_id") not in ids:
        decision["read_task_id"] = None
    if choice == "none":
        decision["read_chunks"] = 0
        return
    chunks = int(decision.get("read_chunks") or 0)
    decision["read_chunks"] = max(0, min(budget, chunks))


# 第二道钳制：模型输出落地前再按 capacity.limits 夹一次，坏输出不会越界
def _clip_feasible(decision: dict, capacity: dict | None) -> None:
    limits = (capacity or {}).get("limits") or {}
    read_cap = max(0, int(limits.get("read_chunks") or 0))
    if read_cap == 0:
        decision["read_choice"] = "none"
        decision["read_task_id"] = None
        decision["read_chunks"] = 0
    else:
        decision["read_chunks"] = min(max(0, int(decision.get("read_chunks") or 0)), read_cap)
    if int(limits.get("compile_pages") or 0) <= 0:
        decision["should_compile"] = False
    if int(limits.get("forage_items") or 0) <= 0:
        decision["should_forage"] = False


def decide(
    state: dict,
    events: list[dict],
    pending_count: int,
    elapsed_hours: float,
    has_batch: bool,
    round_no: int,
    dry_run: bool = False,
    uncompiled: int = 0,
    last_visit_hours: float | None = None,
    open_tasks: list[dict] | None = None,
    read_budget: int = 0,
    ready_tasks: int = 0,
    capacity: dict | None = None,
) -> dict:
    open_tasks = open_tasks or []
    payload = build_input(
        state,
        events,
        pending_count,
        elapsed_hours,
        has_batch,
        uncompiled,
        last_visit_hours,
        open_tasks,
        read_budget,
        ready_tasks,
        capacity,
    )
    if dry_run:
        decision = dict(DEFAULT_DECISION)
        decision["read_chunks"] = min(1, max(0, int(read_budget))) if open_tasks else 0
        decision["read_choice"] = "continue" if open_tasks else "none"
        _clip_feasible(decision, capacity)
        return {"decision": decision, "fallback": True, "dry_run": True}

    text = llm_pool.chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        temperature=0.3,
    )
    decision = None
    if text and text.strip() != llm_pool.BUSY_REPLY:
        decision = parse_decision(text)

    fallback = decision is None
    if fallback:
        decision = dict(DEFAULT_DECISION)
        log.warning("元决策没拿到可用 JSON，回退默认")
    _clip_reading(decision, open_tasks, read_budget)
    _clip_feasible(decision, capacity)
    _append_record(round_no, payload, decision, fallback)
    return {"decision": decision, "fallback": fallback, "dry_run": False}

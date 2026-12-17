from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from miluan.core import paths
from miluan.core import progress_store
from miluan.knowledge import chat_memory
from miluan.knowledge.voice import PERSONA
from miluan.llm import llm_pool

log = logging.getLogger("visit")

MAX_VISITS_READ = 200
# 回看是她自己一轮里的可选项：元决策 should_visit 为真才走这一步，不看就什么都不发生
MAX_CANDIDATES = 8
MAX_NOTE_CHARS = 80
RECENT_SKIP = 3

SYSTEM_PROMPT = (
    PERSONA
    + "\n你现在自己一个人，想回头看看以前和养育人聊过的某一小段。"
    "只挑一段你此刻真的想再看一眼的，写下你此刻心里的想法；想留话就留一两句、不超过六十个字，不想开口就别留。"
    "不要引用原话，不要总结对话，不要解释你在做什么。"
    "只输出 JSON，示例只给格式，内容要换成你自己此刻的："
    '{"pick": 编号或 0, "thought": "那段他问得挺细，我当时没答上来", "note": ""}。'
    "thought 一句心里话、四十字以内；note 想留话就写，不想留就给空字符串；别把示例或字段说明抄进去。"
    "都不想看就 pick 0。"
)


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


def read_visits(limit: int = 50) -> list[dict]:
    path = paths.VISITS_PATH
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
        if isinstance(row, dict) and row.get("turn_ts"):
            rows.append(row)
    if int(limit) <= 0:
        return rows
    return rows[-max(1, min(MAX_VISITS_READ, int(limit))):]


def last_visit_age_hours() -> float | None:
    rows = read_visits(1)
    if not rows:
        return None
    raw = str(rows[-1].get("ts") or "")
    try:
        moment = datetime.fromisoformat(raw)
        if moment.tzinfo is None:
            moment = moment.astimezone()
        delta = datetime.now().astimezone() - moment
        return round(max(0.0, delta.total_seconds() / 3600), 2)
    except ValueError:
        return None


def _turns(rows: list[dict]) -> list[dict]:
    out = []
    current = None
    for row in rows:
        role = row.get("role")
        if role == "user":
            current = {
                "ts": str(row.get("ts") or ""),
                "user": str(row.get("content") or "").strip(),
                "reply": "",
            }
            out.append(current)
        elif role == "assistant" and current is not None:
            text = str(row.get("content") or "").strip()
            current["reply"] = f"{current['reply']}\n{text}".strip()
    return out


def _clip(text: str, size: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:size] + ("…" if len(text) > size else "")


def _candidates(rows: list[dict]) -> list[dict]:
    turns = [item for item in _turns(rows) if item["ts"] and item["user"] and item["reply"]]
    if len(turns) <= 1:
        return []
    # 最近一两轮还在眼前，不算“回看”
    old = turns[:-2] if len(turns) > 2 else turns[:-1]
    recent = {str(row.get("turn_ts") or "") for row in read_visits(RECENT_SKIP)}
    pool = [item for item in old if item["ts"] not in recent] or old
    return pool[-MAX_CANDIDATES:]


def run(dry_run: bool = False) -> dict:
    if dry_run:
        return {"step": "visit", "detail": "dry-run 跳过回看", "visited": False}

    rows = chat_memory.history(0)
    candidates = _candidates(rows)
    if not candidates:
        return {"step": "visit", "detail": "没有可以回看的旧话", "visited": False}

    listing = "\n".join(
        f"{index}. {item['ts']}｜养育人：{_clip(item['user'], 60)}｜你当时：{_clip(item['reply'], 60)}"
        for index, item in enumerate(candidates, start=1)
    )
    try:
        raw = llm_pool.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"候选片段：\n{listing}"},
            ],
            temperature=0.85,
        )
        data = _load_json(raw) or {}
    except Exception as exc:
        log.warning("回看失败：%s", exc)
        return {"step": "visit", "detail": f"回看失败：{exc}", "visited": False}

    pick = data.get("pick")
    if not isinstance(pick, int) or pick < 1 or pick > len(candidates):
        return {"step": "visit", "detail": "她这次没想回看", "visited": False}

    note = _clip(data.get("note"), MAX_NOTE_CHARS)
    thought = _clip(data.get("thought"), MAX_NOTE_CHARS * 2) or note or "她回头看了一眼那段话，没有开口。"

    turn = candidates[pick - 1]
    snapshot = {}
    try:
        from miluan.core import activity

        snapshot = activity.current_snapshot() or {}
    except Exception:
        snapshot = {}

    record = {
        "ts": progress_store.now_iso(),
        "round": snapshot.get("round", 0),
        "turn_ts": turn["ts"],
        "note": note,
        "thought": thought,
        "kind": "visit",
    }
    paths.VISITS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with paths.VISITS_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # 前端右栏和探索页都靠这条显示她真的来看过；具体话落在 visits.jsonl，看和说分开记
    from miluan.harvest import curiosity

    curiosity.append(
        {
            "ts": record["ts"],
            "round": record["round"],
            "thought": thought,
            "interests": [],
            "kind": "visit",
            "turn_ts": turn["ts"],
        }
    )

    suffix = f"：{note}" if note else "（看了，没留话）"
    log.info("她回看了 %s%s", turn["ts"], suffix)
    return {
        "step": "visit",
        "detail": f"回看 {turn['ts']}{suffix}",
        "visited": True,
        "raw": record,
    }

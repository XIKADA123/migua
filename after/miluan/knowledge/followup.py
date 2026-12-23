from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from miluan.core import paths
from miluan.core import progress_store
from miluan.harvest import curiosity
from miluan.knowledge import qa
from miluan.knowledge import chat_memory
from miluan.knowledge import questions
from miluan.knowledge.voice import PERSONA, judgment_note
from miluan.llm import llm_pool

log = logging.getLogger("followup")

MIN_SILENCE_MINUTES = 10
MAX_SILENCE_HOURS = 24
# 条件：最后一句是她说的、沉默 10 分钟到 24 小时、同一轮只接一次；且等核心步骤跑完才考虑
MAX_READ = 100
MAX_TEXT_CHARS = 80

SYSTEM_PROMPT = (
    PERSONA
    + "\n你刚忙完一轮，想起刚才和养育人的对话。"
    "如果此刻还有一句真想说的，就接着说；没有就别说。"
    "不要每轮都来；你上一句主动接的话还没人回，就先停。"
    "接着当前话题，用你自己的语气，一到两句，不超过六十个字，不要重复已经说过的。"
    "句子写完整，别为了短把词剪半；也别评价他说得具体不具体。"
    "只输出 JSON，示例只给格式，内容要换成你自己此刻的："
    '{"say": true, "text": "那个词我还没弄明白，你再说说"}。'
    "没有想说的就把 say 设成 false；别把示例或字段说明抄进去。"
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


def _age_minutes(raw: str) -> float | None:
    try:
        moment = datetime.fromisoformat(str(raw or ""))
        if moment.tzinfo is None:
            moment = moment.astimezone()
        delta = datetime.now().astimezone() - moment
        return delta.total_seconds() / 60
    except ValueError:
        return None


def read_followups(limit: int = 20) -> list[dict]:
    path = paths.FOLLOWUPS_PATH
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
        if isinstance(row, dict) and row.get("ts") and row.get("text"):
            rows.append(row)
    return rows[-max(1, min(MAX_READ, int(limit))):]


def _clip(text: str, size: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:size] + ("…" if len(text) > size else "")


def run(dry_run: bool = False) -> dict:
    if dry_run:
        return {"step": "followup", "detail": "dry-run 跳过接话", "said": False}

    rows = chat_memory.history(20)
    if len(rows) < 2:
        return {"step": "followup", "detail": "还没有可接的对话", "said": False}

    last = rows[-1]
    if last.get("role") != "assistant":
        return {"step": "followup", "detail": "等你先说完", "said": False}

    last_user = next((row for row in reversed(rows) if row.get("role") == "user"), None)
    if not last_user:
        return {"step": "followup", "detail": "还没有你开过口", "said": False}

    silence = _age_minutes(last.get("ts", ""))
    if silence is None:
        return {"step": "followup", "detail": "时间读不出来，跳过", "said": False}
    if silence < MIN_SILENCE_MINUTES:
        return {"step": "followup", "detail": f"才过了 {int(silence)} 分钟，不接", "said": False}
    if silence > MAX_SILENCE_HOURS * 60:
        return {"step": "followup", "detail": "这段对话太久了，不接", "said": False}

    topic_ts = str(last_user.get("ts") or "")
    if any(str(row.get("topic_ts") or "") == topic_ts for row in read_followups(MAX_READ)):
        return {"step": "followup", "detail": "这一轮已经接过，等你回", "said": False}

    lines = []
    for row in rows[-6:]:
        who = "养育人" if row.get("role") == "user" else "你"
        lines.append(f"{who}：{row.get('content', '')}")
    # 接话要接上当前这条线：带上她自己问过的问题及处理结果，别问完花草转头聊脑机接口
    try:
        for line in questions.recent_thread(limit_questions=5, limit_chat=0, limit_facts=2):
            if line not in lines:
                lines.append(line)
    except Exception as exc:
        log.debug("接话缺问题上下文：%s", exc)
    # 接话要有据：带上她自己最近在想的事和相关笔记，别凭空换话题
    try:
        thought = str((curiosity.latest() or {}).get("thought") or "").strip()
        if thought:
            lines.append(f"你最近在想：{thought}")
        probe = str(last_user.get("content") or "")
        for page in qa.rank_pages(qa.load_pages(), probe, qa.min_confidence())[:2]:
            snippet = "；".join(page.get("snippets") or []) or str(page.get("body") or "")
            lines.append(f"你翻到过：{snippet[:200]}")
        judged = judgment_note(qa.pick_judgments(probe)[:2])
        if judged:
            lines.append(judged)
    except Exception as exc:
        log.debug("接话上下文缺一块：%s", exc)
    lines.append("你现在想不想再接着说一句？如果要接，就接上面这条线，别另起一个不相干的话题。")

    try:
        raw = llm_pool.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "\n".join(lines)},
            ],
            temperature=0.85,
        )
        data = _load_json(raw) or {}
    except Exception as exc:
        log.warning("接话失败：%s", exc)
        return {"step": "followup", "detail": f"接话失败：{exc}", "said": False}

    if data.get("say") is not True:
        return {"step": "followup", "detail": "她这次没想接", "said": False}

    text = _clip(data.get("text"), MAX_TEXT_CHARS)
    if not text:
        return {"step": "followup", "detail": "她想接，但没说出来", "said": False}

    # 先落「她接着说」这条：它同时是“这一轮接过了”的凭证，落不下就别只往对话流塞半句
    record = {
        "ts": progress_store.now_iso(),
        "text": text,
        "topic_ts": topic_ts,
        "after_ts": str(last.get("ts") or ""),
        "round": 0,
    }
    try:
        from miluan.core import activity

        snapshot = activity.current_snapshot() or {}
        record["round"] = snapshot.get("round", 0)
    except Exception:
        pass

    path = paths.FOLLOWUPS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    try:
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        # 记进对话记忆，下一次她记得自己说过
        chat_memory.append("assistant", text)
    except Exception as exc:
        # 对话没记成就把这条撤回去：不然卡片上有、对话里没有，下一轮还会再冒一遍
        path.write_text(previous, encoding="utf-8")
        log.warning("接话没记下来：%s", exc)
        return {"step": "followup", "detail": f"接话没记下来：{exc}", "said": False}

    log.info("她接着说：%s", text)
    return {"step": "followup", "detail": f"接着说：{text}", "said": True, "raw": record}

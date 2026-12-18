from __future__ import annotations

import json
import logging
import re

from miluan.llm import llm_pool
from miluan.knowledge import qa
from miluan.harvest import queue_store
from miluan.core.progress_store import now_iso

# 用户消息不在写文件中途插入，只在步骤结束的检查点处理；能不能停先查 step_policy
ACTIONS = {"INTERRUPT_NOW", "QUEUE_AFTER_STEP", "REFUSE"}
MAX_REFUSED = 2
MAX_REASON_CHARS = 30
# 排队这句允许等模型多久；等不到就退回待处理，别记成她答过
QUEUE_WAIT_SECONDS = 180
QUEUE_TRIES = 3

SYSTEM_PROMPT = (
    "你是麋鸹的打断判断器。用户在你干活时发来一句话，你只判断这句话值不值得现在停。"
    "只输出 JSON："
    '{"action":"INTERRUPT_NOW 或 QUEUE_AFTER_STEP 或 REFUSE","reason":"不超过三十字的独白"}。'
    "INTERRUPT_NOW 表示停下剩余步骤马上回答；"
    "QUEUE_AFTER_STEP 表示等当前步骤结束再处理；"
    "REFUSE 表示这轮不处理。不要输出其他文字。"
)

log = logging.getLogger("interrupt")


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
    action = data.get("action")
    if action not in ACTIONS:
        return None
    reason = data.get("reason")
    reason = str(reason).strip()[:MAX_REASON_CHARS] if reason else "没写理由"
    return {"action": action, "reason": reason or "没写理由"}


def refused_count(messages: list[dict]) -> int:
    # 连续两条被拒后下一条强制排队，不再让模型说 REFUSE
    return sum(
        1
        for message in messages
        if message.get("status") == "refused" and message.get("last_decision") == "REFUSE"
    )


def decide(step_name: str, interruptible: bool, message: dict, messages: list[dict]) -> dict:
    if not interruptible:
        return {"action": "QUEUE_AFTER_STEP", "reason": "当前步骤不可打断"}
    refused = refused_count(messages)
    if refused >= MAX_REFUSED:
        return {"action": "QUEUE_AFTER_STEP", "reason": "连续拒绝已达上限"}

    payload = {
        "step": step_name,
        "message": str(message.get("content") or "")[:200],
        "refused_before": refused,
    }
    text = llm_pool.chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        temperature=0.2,
    )
    if not text or text.strip() == llm_pool.BUSY_REPLY:
        return {"action": "QUEUE_AFTER_STEP", "reason": "模型没空，先排队"}
    decision = parse_decision(text)
    if decision is None:
        return {"action": "QUEUE_AFTER_STEP", "reason": "判定格式不对，先排队"}
    return decision


def _answer_message(message: dict, decision: dict) -> None:
    queue_store.update_status(
        message["id"],
        "processing",
        last_decision=decision["action"],
        last_decision_reason=decision["reason"],
    )
    result = qa.ask(
        str(message.get("content") or ""),
        topic=str(message.get("topic") or ""),
        reply_to=str(message.get("reply_to") or ""),
        reply_ts=str(message.get("reply_ts") or ""),
        wait_seconds=QUEUE_WAIT_SECONDS,
    )
    if result.get("abandoned"):
        # 模型还没算完：这条退回队里下轮再试，不能当她已经答过
        tries = int(message.get("tries") or 0) + 1
        if tries < QUEUE_TRIES:
            queue_store.update_status(
                message["id"],
                "pending",
                tries=tries,
                last_decision=decision["action"],
                last_decision_reason="模型还没回，下轮再试",
            )
            return
        qa.remember_unanswered(
            str(message.get("content") or ""),
            topic=str(message.get("topic") or ""),
            reply_to=str(message.get("reply_to") or ""),
            reply_ts=str(message.get("reply_ts") or ""),
        )
        queue_store.update_status(
            message["id"],
            "failed",
            tries=tries,
            last_decision=decision["action"],
            last_decision_reason="等了这么久还没接上",
        )
        return
    queue_store.update_status(
        message["id"],
        "done",
        result_answer=result.get("answer"),
        processed_ts=now_iso(),
        last_decision=decision["action"],
        last_decision_reason=decision["reason"],
    )


def handle_pending(step_name: str, interruptible: bool) -> dict:
    outcome = {"step": step_name, "action": None, "processed": 0, "interrupted": False}
    while True:
        data = queue_store.list_queue()
        messages = [item for item in data.get("messages", []) if isinstance(item, dict)]
        pending = [item for item in messages if item.get("status") == "pending"]
        if not pending:
            return outcome

        message = pending[0]
        if not message.get("id"):
            log.warning("队列里有消息缺 id，跳过检查点")
            return outcome
        decision = decide(step_name, interruptible, message, messages)
        outcome["action"] = decision["action"]

        if decision["action"] == "REFUSE":
            attempts = int(message.get("attempts") or 0) + 1
            queue_store.update_status(
                message["id"],
                "refused",
                attempts=attempts,
                last_decision="REFUSE",
                last_decision_reason=decision["reason"],
            )
            outcome["processed"] += 1
            log.info("拒绝处理消息 %s：%s", message["id"], decision["reason"])
            continue

        try:
            _answer_message(message, decision)
        except Exception:
            log.exception("消息 %s 处理失败", message["id"])
            queue_store.update_status(message["id"], "failed", processed_ts=now_iso())
            outcome["processed"] += 1
            continue
        outcome["processed"] += 1
        log.info("处理消息 %s：%s", message["id"], decision["action"])
        if decision["action"] == "INTERRUPT_NOW":
            outcome["interrupted"] = True
            return outcome


def checkpoint(step_name: str, interruptible: bool, summary: dict) -> bool:
    outcome = handle_pending(step_name, interruptible)
    if outcome["action"]:
        summary.setdefault("interrupts", []).append(outcome)
    return bool(outcome["interrupted"])

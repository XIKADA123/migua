from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from miluan.core import paths
from miluan.core import progress_store
from miluan.harvest import curiosity
from miluan.knowledge import chat_memory
from miluan.knowledge.voice import PERSONA
from miluan.llm import llm_pool

log = logging.getLogger("invite")

# 留不留由她自己定；拒绝后 24 小时内不再问同一段；接受时写一条 visits(kind=invite)，前端按“她说过”处理
MAX_TEXT_CHARS = 80
COOLDOWN_HOURS = 24
MAX_READ = 200

SYSTEM_PROMPT = (
    PERSONA
    + "\n养育人刚从你们以前聊过的一段里，回来叫你留一句话。"
    "留不留由你自己决定：想留就用你现在的语气留一两句、不超过六十个字；"
    "不想留也可以拒绝，但要把拒绝的话说出来，别敷衍成客服腔。"
    "不要引用原话，不要总结对话，不要解释你在做什么。"
    "只输出 JSON，示例只给格式，内容要换成你自己的："
    '{"leave": true, "text": "那段我后来又想过了"}。'
    "拒绝就把 leave 设成 false、text 写拒绝的原话；别把示例或字段说明抄进去。"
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


def _clip(text: str, size: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:size] + ("…" if len(text) > size else "")


def read_invites(limit: int = MAX_READ) -> list[dict]:
    path = paths.INVITES_PATH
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
    return rows[-max(1, min(MAX_READ, int(limit))):]


def _age_hours(raw: str) -> float | None:
    try:
        moment = datetime.fromisoformat(str(raw or ""))
        if moment.tzinfo is None:
            moment = moment.astimezone()
        delta = datetime.now().astimezone() - moment
        return delta.total_seconds() / 3600
    except ValueError:
        return None


def _cooling(turn_ts: str) -> dict | None:
    for row in reversed(read_invites()):
        if str(row.get("turn_ts") or "") != turn_ts:
            continue
        if row.get("accepted"):
            return None
        age = _age_hours(str(row.get("ts") or ""))
        if age is not None and age < COOLDOWN_HOURS:
            return row
        return None
    return None


def _segment(turn_ts: str) -> str:
    # 全量档案里找，旧话题也能被邀请，不只看滚动窗口
    rows = chat_memory.read_all()
    start = None
    for index, row in enumerate(rows):
        if row.get("role") == "user" and str(row.get("ts") or "") == turn_ts:
            start = index
            break
    if start is None:
        return ""
    lines = []
    for row in rows[start:start + 6]:
        if row.get("role") == "user" and lines:
            break
        who = "养育人" if row.get("role") == "user" else "你"
        text = _clip(row.get("content"), 120)
        if text:
            lines.append(f"{who}：{text}")
    return "\n".join(lines)


def _append_invite(record: dict) -> None:
    paths.INVITES_PATH.parent.mkdir(parents=True, exist_ok=True)
    with paths.INVITES_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _round() -> int:
    try:
        from miluan.core import activity

        snapshot = activity.current_snapshot() or {}
        return int(snapshot.get("round") or 0)
    except Exception:
        return 0


def invite(turn_ts: str) -> dict:
    turn_ts = str(turn_ts or "").strip()[:64]
    if not turn_ts:
        raise ValueError("turn_ts 不能为空")

    blocked = _cooling(turn_ts)
    if blocked is not None:
        return {
            "step": "invite",
            "accepted": False,
            "text": str(blocked.get("text") or "她刚拒绝过，先不问了。"),
            "cooldown": True,
        }

    context = _segment(turn_ts)
    if not context:
        raise LookupError("没有找到这段旧话")

    try:
        raw = llm_pool.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"你们当时说的是：\n{context}\n\n养育人现在叫你留一句。"},
            ],
            temperature=0.85,
        )
        data = _load_json(raw) or {}
    except Exception as exc:
        log.warning("邀请留言失败：%s", exc)
        raise RuntimeError(f"邀请留言失败：{exc}") from exc

    text = _clip(data.get("text"), MAX_TEXT_CHARS)
    accepted = data.get("leave") is True and bool(text)
    if not text:
        text = "她看了半天，没说要不要留。"

    ts = progress_store.now_iso()
    round_no = _round()
    record = {
        "ts": ts,
        "round": round_no,
        "turn_ts": turn_ts,
        "accepted": accepted,
        "text": text,
    }
    _append_invite(record)

    if accepted:
        visit_record = {
            "ts": ts,
            "round": round_no,
            "turn_ts": turn_ts,
            "note": text,
            "thought": text,
            "kind": "invite",
            "invited": True,
        }
        paths.VISITS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with paths.VISITS_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(visit_record, ensure_ascii=False) + "\n")

    curiosity.append(
        {
            "ts": ts,
            "round": round_no,
            "thought": text,
            "interests": [],
            "kind": "invite" if accepted else "invite_refused",
            "turn_ts": turn_ts,
        }
    )

    log.info("邀请留言 %s：%s", "接受" if accepted else "拒绝", text)
    return {"step": "invite", "accepted": accepted, "text": text}

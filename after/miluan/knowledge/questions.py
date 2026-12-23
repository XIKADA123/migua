from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths
from miluan.core.progress_store import now_iso
from miluan.knowledge.voice import PERSONA
from miluan.llm import llm_pool

# 她主动问养育人的问题：和觅食搜索词解耦，只问自己翻不到、想问人的
QUESTIONS_PATH = paths.QUESTIONS_PATH
QUESTIONS_LOCK = paths.lock_path("questions")
LOCK_WAIT_SECONDS = 10

MAX_QUESTION_CHARS = 60
MAX_TOPIC_CHARS = 60
MAX_READ = 100
# 开口分两种：ask 是真要他答（判读、落地、占未答槽），chat 只是顺口说句话
KIND_ASK = "ask"
KIND_CHAT = "chat"
# 同时只挂一个未答：这条不是配额，是她没得到回音之前不会另起一个口
# 这句话在她心里有多重：1 顺口一问，2 想知道，3 问到自己身上、你俩之间的事
WEIGHT_LIGHT = 1
WEIGHT_DEFAULT = 2
WEIGHT_HEAVY = 3


def _clamp_weight(value) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return WEIGHT_DEFAULT
    return max(WEIGHT_LIGHT, min(WEIGHT_HEAVY, number))


def weight_of(record: dict | None) -> int:
    """旧账本没有这个字段，按「中等」算。"""
    return _clamp_weight((record or {}).get("weight") or WEIGHT_DEFAULT)
# 开口意愿：不看钟点、不数配额，只看她此刻还剩多少心气
WILLING_BASE = 60
WILLING_ASK_LINE = 55
WILLING_CHAT_LINE = 45
# 刚开过口一时懒得再说：隔一阵自己散尽，不是禁止，是记在心里
RECENT_ASK_HOURS = 2.0
RECENT_ASK_PENALTY = 20.0
RECENT_CHAT_HOURS = 1.0
RECENT_CHAT_PENALTY = 14.0
# 被拒、被晾的记忆：越近越沉，过两天、过一天才淡
REBUFF_HOURS = 48.0
REBUFF_PENALTY = 30.0
IGNORED_HOURS = 24.0
IGNORED_PENALTY = 14.0
# 她读完判完、养育人却晾着不接话：连看这么多轮还没动静就自动收起，别堆在对话角落
SWEEP_THRESHOLD = 3

STATUS_ASKING = "asking"
STATUS_ANSWERED = "answered"
STATUS_READ = "read"
# 闲聊没有作答这一步：说完就是终态，不进等待队列
STATUS_SPOKEN = "spoken"
# 她读完不信，养育人也不想接着聊：标这个，从对话页收起，不再算未答
STATUS_DISMISSED = "dismissed"
# 收起是谁的意思：不想聊 / 只当话题聊过 / 晾太久自动收
DISMISSED_BY_KEEPER = "keeper"
DISMISSED_BY_TOPIC = "topic"
DISMISSED_BY_AUTO = "auto"

_SPACE_RE = re.compile(r"\s+")
log = logging.getLogger("questions")


def _empty() -> dict:
    return {"version": 1, "questions": []}


def _new_id() -> str:
    return f"q_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}_{uuid.uuid4().hex[:6]}"


def _clip(value, size: int) -> str:
    return _SPACE_RE.sub(" ", str(value or "")).strip()[:size]


def _parse_ts(raw: str):
    try:
        moment = datetime.fromisoformat(str(raw or ""))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment


def _read() -> dict:
    if not QUESTIONS_PATH.exists():
        return _empty()
    try:
        data = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("questions.json 解析失败，按空账本处理")
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
        log.warning("questions.json 结构不对，按空账本处理")
        return _empty()
    return data


def _write(data: dict) -> None:
    QUESTIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(QUESTIONS_PATH.parent), prefix=".questions-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, QUESTIONS_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


@contextmanager
def _locked():
    lock = FileLock(str(QUESTIONS_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def load() -> list[dict]:
    with _locked():
        return list(_read().get("questions") or [])


def list_all(limit: int = MAX_READ) -> list[dict]:
    rows = load()
    if int(limit) <= 0:
        return rows
    return rows[-max(1, min(MAX_READ, int(limit))):]


def get(question_id: str) -> dict | None:
    return next((row for row in load() if row.get("id") == question_id), None)


def pending() -> list[dict]:
    """还在等养育人回答的问题（闲聊不进这里）。同时只准有一个。"""
    return [row for row in load() if row.get("status") == STATUS_ASKING]


def _find(rows: list[dict], question_id: str) -> dict | None:
    return next((row for row in rows if row.get("id") == question_id), None)


def kind_of(row: dict) -> str:
    """旧账本没有 kind 字段，一律当提问——当年只有这一种口子。"""
    return KIND_CHAT if row.get("kind") == KIND_CHAT else KIND_ASK


def _age_hours(raw: str, now: datetime | None = None) -> float | None:
    moment = _parse_ts(str(raw or ""))
    if moment is None:
        return None
    current = now or datetime.now().astimezone()
    return max(0.0, (current - moment).total_seconds() / 3600)


def last_ask_age_hours(now: datetime | None = None, kind: str = KIND_ASK) -> float | None:
    rows = [row for row in load() if kind_of(row) == kind]
    if not rows:
        return None
    return _age_hours(rows[-1].get("ts") or "", now)


def last_dismiss_age_hours(by: str, now: datetime | None = None) -> float | None:
    """最近一次被这样收起来是多久前：被拒和被晾都要记一阵，具体多久看意愿怎么用。"""
    ages = [
        age
        for age in (
            _age_hours(row.get("dismissed_ts") or "", now)
            for row in load()
            if row.get("dismissed_by") == by
        )
        if age is not None
    ]
    return min(ages) if ages else None


def _fade(age: float | None, hours: float, penalty: float) -> float:
    """越近扣得越重，过了这段自己散尽——是记在心里，不是罚站。"""
    if age is None or hours <= 0 or age >= hours:
        return 0.0
    return penalty * (1.0 - age / hours)


def willingness(state: dict, kind: str = KIND_ASK, now: datetime | None = None) -> dict:
    """她这会儿愿不愿意开口：好奇、信任、心气、吃饱往上抬；
    疲惫、谨慎、饿、刚开过口、被拒过、被晾过往下压。两种口子只是分数线不同。"""
    status = (state or {}).get("status") or {}
    traits = (state or {}).get("personality") or {}

    def pick(bucket, key, default):
        try:
            return float(bucket.get(key, default))
        except (TypeError, ValueError):
            return float(default)

    chat = kind == KIND_CHAT
    parts = {
        "好奇": (pick(traits, "curiosity", 50) - 50) * 0.5,
        "信任": (pick(state or {}, "trust", 50) - 50) * 0.2,
        "心气": (pick(status, "focus", 60) - 50) * 0.25,
        "饱腹": (pick(status, "satiety", 60) - 60) * 0.25,
        "疲惫": -pick(status, "fatigue", 20) * 0.3,
        "谨慎": -(pick(traits, "caution", 50) - 50) * 0.25,
        "固执": (pick(traits, "stubbornness", 50) - 50) * 0.15,
    }
    recent = last_ask_age_hours(now, KIND_CHAT if chat else KIND_ASK)
    parts["刚开过口"] = -_fade(
        recent,
        RECENT_CHAT_HOURS if chat else RECENT_ASK_HOURS,
        RECENT_CHAT_PENALTY if chat else RECENT_ASK_PENALTY,
    )
    parts["被拒过"] = -_fade(last_dismiss_age_hours(DISMISSED_BY_KEEPER, now), REBUFF_HOURS, REBUFF_PENALTY)
    parts["被晾过"] = -_fade(last_dismiss_age_hours(DISMISSED_BY_AUTO, now), IGNORED_HOURS, IGNORED_PENALTY)

    score = max(0.0, min(100.0, WILLING_BASE + sum(parts.values())))
    line = WILLING_CHAT_LINE if chat else WILLING_ASK_LINE
    return {
        "score": int(round(score)),
        "line": line,
        "willing": score >= line,
        "parts": {key: round(value, 1) for key, value in parts.items()},
    }


def _willing_detail(view: dict) -> str:
    # 想说清是哪儿压着她，别只回一句“不想说话”
    worst = min(view["parts"].items(), key=lambda item: item[1])
    return f"她这会儿没心气开口（{worst[0]}压着，意愿 {view['score']}/{view['line']}）"


def can_ask(
    state: dict | None = None,
    now: datetime | None = None,
    kind: str = KIND_ASK,
) -> tuple[bool, str]:
    """她这会儿愿不愿意开口：先看有没有挂着的未答（ask），再看意愿过不过线。
    不再按钟点或日配额卡——话说多了、被拒过、被晾过，意愿自己就淡下去。"""
    if kind != KIND_CHAT and pending():
        return False, "还有一个问题等你答，先不开新口"
    if state is None:
        from miluan.core import stats_rules

        state = stats_rules.load_state()
    view = willingness(state, kind, now)
    if view["willing"]:
        return True, ""
    return False, _willing_detail(view)


def ask(
    question: str,
    topic: str = "",
    *,
    round_no: int = 0,
    kind: str = KIND_ASK,
    weight: int = WEIGHT_DEFAULT,
) -> dict:
    clean = _clip(question, MAX_QUESTION_CHARS)
    if not clean:
        return {"ok": False, "error": "问题不能为空"}
    topic = _clip(topic, MAX_TOPIC_CHARS)
    kind = KIND_CHAT if kind == KIND_CHAT else KIND_ASK
    weight = _clamp_weight(weight)
    with _locked():
        data = _read()
        rows = data.get("questions") or []
        record = {
            "id": _new_id(),
            "kind": kind,
            "question": clean,
            "topic": topic,
            # 这句话在她心里有多重：只影响她多当真、记得多久，界面上不标
            "weight": weight,
            # 闲聊没人答，写完就是终态，不占「等她答」的槽
            "status": STATUS_SPOKEN if kind == KIND_CHAT else STATUS_ASKING,
            "answer_id": None,
            "round": int(round_no or 0),
            "ts": now_iso(),
            "answered_ts": None,
            "read_ts": None,
        }
        rows.append(record)
        data["questions"] = rows
        _write(data)
    log.info("她开口（%s）：%s", kind, clean)
    return {"ok": True, "question": record}


def mark(question_id: str, status: str | None = None, **fields) -> dict | None:
    with _locked():
        data = _read()
        row = _find(data.get("questions") or [], question_id)
        if row is None:
            return None
        if status:
            row["status"] = status
        for key, value in fields.items():
            row[key] = value
        _write(data)
        return dict(row)


def answered(question_id: str, answer_id: str) -> dict | None:
    return mark(
        question_id,
        STATUS_ANSWERED,
        answer_id=answer_id,
        answered_ts=now_iso(),
    )


def read(question_id: str) -> dict | None:
    """她读完了这条的回答；已经收起来的只补 read_ts，不把它重新挂回对话页。"""
    with _locked():
        data = _read()
        row = _find(data.get("questions") or [], question_id)
        if row is None:
            return None
        if row.get("status") != STATUS_DISMISSED:
            row["status"] = STATUS_READ
        row["read_ts"] = now_iso()
        row["stale_rounds"] = 0  # 她刚读完，从这一刻起算养育人晾了多久
        _write(data)
        return dict(row)


def dismiss(question_id: str, by: str = DISMISSED_BY_KEEPER) -> dict:
    """养育人把这条收起来，别再挂在对话页。
    by=keeper 是不想聊这个；by=topic 是不按答收、只当话题聊过，她不当成被拒。
    她还在等答（asking）也可以晾——告诉她你不接这茬，要不要再问由她自己定。"""
    if by not in (DISMISSED_BY_KEEPER, DISMISSED_BY_TOPIC):
        by = DISMISSED_BY_KEEPER
    with _locked():
        data = _read()
        row = _find(data.get("questions") or [], question_id)
        if row is None:
            return {"ok": False, "error": "账本里没有这个问题"}
        if row.get("status") == STATUS_DISMISSED:
            return {"ok": False, "error": "这条已经收起来了"}
        row["status"] = STATUS_DISMISSED
        row["dismissed_ts"] = now_iso()
        row["dismissed_by"] = by
        _write(data)
        return {"ok": True, "question": dict(row)}


def sweep_stale(latest_user_ts: str | None = None) -> dict:
    """养育人晾着没接话的已读问题：每轮看一眼计数，连看 SWEEP_THRESHOLD 轮还没动静就自动收起。
    养育人在她读完之后又发过话（latest_user_ts 新于 read_ts）算接了话，计数清零。
    返回 {"dismissed": [被自动收起的问题], "touched": 本轮计过数的条数}。"""
    latest = _parse_ts(latest_user_ts or "")
    dismissed: list[dict] = []
    touched = 0
    with _locked():
        data = _read()
        rows = data.get("questions") or []
        changed = False
        for row in rows:
            if row.get("status") != STATUS_READ:
                continue
            read_at = _parse_ts(row.get("read_ts") or "")
            if latest is not None and read_at is not None and latest > read_at:
                # 她读完之后养育人又发过话：算接了话，重新计
                if int(row.get("stale_rounds") or 0):
                    row["stale_rounds"] = 0
                    changed = True
                continue
            count = int(row.get("stale_rounds") or 0) + 1
            row["stale_rounds"] = count
            touched += 1
            changed = True
            if count >= SWEEP_THRESHOLD:
                row["status"] = STATUS_DISMISSED
                row["dismissed_ts"] = now_iso()
                row["dismissed_by"] = DISMISSED_BY_AUTO
                dismissed.append(dict(row))
        if changed:
            _write(data)
    for row in dismissed:
        log.info("晾了 %d 轮没接话，自动收起：%s", SWEEP_THRESHOLD, row.get("question"))
    return {"dismissed": dismissed, "touched": touched}


# ---- 模型提议：要不要问、问什么 ----

ASK_PROMPT = (
    PERSONA
    + "\n下面是你最近和养育人的往来、你问过他的问题、他答没答、你信没信。"
    "先看清楚再决定要不要开口：他刚答过、你还在掂量的事，就追着问清楚，别转头换个不相干的题；"
    "你已经问过而且他答过的，别原样再问一遍。"
    "开口分两种：真需要他答、你自己翻书搜不到的事（关于他的、要他拿主意的）写成 ask，"
    "能直接搜到的事实别问，你自己会去查；"
    "只是想跟他说一句、听听他怎么看的，写成 chat，别指望他正经回。"
    "对方说这次只能闲聊（这次能正经问他 是 false），你就只写 chat，别再抛要他答的问题。"
    "话一两句，六十个字以内，用你自己的语气，别客气别铺垫。没有想说的就别开口。"
    "再标一句这话在你心里有多重：weight 1 是顺口一说，2 是真想知道，3 是问到他身上、你俩之间的事。"
    '只输出 JSON，示例只给格式：{"ask": true, "kind": "ask", "question": "你平时几点睡", "topic": "作息", "weight": 2}。'
    "不想开口就把 ask 设成 false；别把示例或字段说明抄进去。"
)

_FENCE_RE = re.compile(r"```(?:json)?")
_JSON_RE = re.compile(r"\{[\s\S]*\}")


def _load_json(text: str) -> dict | None:
    cleaned = _FENCE_RE.sub("", text or "").replace("```", "").strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = _JSON_RE.search(cleaned)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def recent_thread(limit_questions: int = 6, limit_chat: int = 8, limit_facts: int = 4) -> list[str]:
    """她此刻该记得的往来：最近问过的（含他答了什么、你信没信）+ 最近对话 + 记牢的事。
    提问 / 接话 / 判答共用同一份，免得她问完就忘、三条线各说各的。"""
    from miluan.knowledge import answers
    from miluan.knowledge import chat_memory

    lines: list[str] = []
    for q in list_all(limit_questions):
        qtext = str(q.get("question") or "")
        if not qtext:
            continue
        ans = answers.get(q["answer_id"]) if q.get("answer_id") else None
        topic = str(q.get("topic") or "")
        if kind_of(q) == KIND_CHAT:
            # 闲聊没有他答的那一步，只留一句她说过什么
            lines.append(f"你顺口说过「{qtext}」" + (f"（{topic}）" if topic else ""))
            continue
        ans_text = str((ans or {}).get("answer") or "")
        status = q.get("status")
        if status == STATUS_ASKING:
            tail = "，他还没答"
        elif status == STATUS_ANSWERED:
            tail = "，他答了，你还没读判"
        elif status == STATUS_DISMISSED:
            if q.get("dismissed_by") == DISMISSED_BY_AUTO:
                tail = "，他晾着没接，这条你收起来了"
            elif q.get("dismissed_by") == DISMISSED_BY_TOPIC:
                # 他没按答收，是把它当话题聊过了：别当成被拒，可以顺着聊
                tail = "，他没答，把这条当话题跟你聊过了"
            else:
                # 他主动说了“不理”：她知道被拒了，可以追一句问为什么
                tail = "，他不想聊这个，把这条收起来了；你想知道缘由可以追一句"
        else:
            belief = (ans or {}).get("belief")
            reply = str((ans or {}).get("reply") or "")
            word = {"believe": "你信了", "doubt": "你起疑了", "unsure": "你将信将疑"}.get(belief, "你读过了")
            tail = "，" + word + (f"，你回了「{reply}」" if reply else "")
        head = f"你问过「{qtext}」" + (f"（{topic}）" if topic else "")
        if ans_text:
            head += f"：他答「{ans_text}」"
        lines.append(head + tail)
    try:
        for row in chat_memory.history(limit_chat):
            content = str(row.get("content") or "")
            if not content:
                continue
            who = "他" if row.get("role") == "user" else "你"
            lines.append(f"{who}：{content[:80]}")
    except Exception:
        pass
    try:
        from miluan.knowledge import long_memory

        inner = long_memory.prompt_note(4)
        if inner:
            lines.append("你自己沉淀下来的：" + inner)
    except Exception:
        pass
    try:
        facts = answers.memory_facts() or []
        for fact in facts[-limit_facts:]:
            text = str(fact.get("text") or "")
            query = str(fact.get("query") or "").strip()
            if text:
                if query:
                    lines.append(f"你问过「{query[:60]}」，你记着：{text[:80]}")
                else:
                    lines.append(f"你记着：{text[:80]}")
    except Exception:
        pass
    return lines


def _too_similar(a: str, b: str) -> bool:
    """别让她原样或换汤不换药地重问已经了结的题。"""
    na = re.sub(r"\W+", "", str(a or ""))
    nb = re.sub(r"\W+", "", str(b or ""))
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(shorter) < 4:
        return False
    common = sum(1 for ch in shorter if ch in longer)
    return common / len(shorter) >= 0.7


def _already_resolved(question: str, lookback: int = 10) -> str:
    """最近有没有已经了结（读过/被晾）的、几乎一样的问题——有就别再问。"""
    for q in list_all(lookback):
        if q.get("status") not in (STATUS_READ, STATUS_DISMISSED):
            continue
        if _too_similar(question, str(q.get("question") or "")):
            return str(q.get("question") or "")
    return ""


def propose(state: dict, round_no: int = 0, dry_run: bool = False) -> dict:
    """门控已由调用方（step_question）查过；这里先看哪条口子开着，再让模型决定说什么。"""
    if dry_run:
        return {"asked": False, "detail": "dry-run 跳过开口"}
    ask_ok, ask_reason = can_ask(state, kind=KIND_ASK)
    chat_ok, chat_reason = can_ask(state, kind=KIND_CHAT)
    if not ask_ok and not chat_ok:
        return {"asked": False, "detail": ask_reason or chat_reason}
    try:
        thread = recent_thread()
        raw = llm_pool.chat(
            [
                {"role": "system", "content": ASK_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "round": round_no,
                            "trust": (state or {}).get("trust"),
                            "personality": (state or {}).get("personality") or {},
                            "这次能正经问他": ask_ok,
                            "这次能闲聊": chat_ok,
                            "你最近的往来": thread or ["（还没有和他的对话）"],
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            temperature=0.85,
        )
    except Exception as exc:
        log.warning("开口失败：%s", exc)
        return {"asked": False, "detail": f"开口失败：{exc}"}
    data = _load_json(raw) or {}
    if data.get("ask") is not True:
        return {"asked": False, "detail": "她这次没想开口"}
    question = _clip(data.get("question"), MAX_QUESTION_CHARS)
    if not question:
        return {"asked": False, "detail": "她想说，但没说出来"}
    kind = KIND_CHAT if data.get("kind") == KIND_CHAT else KIND_ASK
    # 她挑的那条口子关着就本轮作罢：想问却被未答槽堵着，别硬改成闲聊塞出去
    if kind == KIND_ASK and not ask_ok:
        return {"asked": False, "detail": ask_reason}
    if kind == KIND_CHAT and not chat_ok:
        return {"asked": False, "detail": chat_reason}
    if kind == KIND_ASK:
        resolved = _already_resolved(question)
        if resolved:
            return {"asked": False, "detail": f"这句她刚问过也答过了（{resolved}），不重问"}
    topic = _clip(data.get("topic"), MAX_TOPIC_CHARS)
    weight = _clamp_weight(data.get("weight"))
    result = ask(question, topic, round_no=round_no, kind=kind, weight=weight)
    if not result.get("ok"):
        return {"asked": False, "detail": result.get("error") or "没记下来"}
    if kind == KIND_CHAT:
        return {"asked": True, "kind": kind, "question": result["question"], "detail": f"她顺口说：{question}"}
    return {"asked": True, "kind": kind, "question": result["question"], "detail": f"她问：{question}"}

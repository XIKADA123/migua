from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import jieba
from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths
from miluan.core.progress_store import now_iso
from miluan.knowledge import chat_memory
from miluan.knowledge import followup
from miluan.knowledge import keeper_notes
from miluan.knowledge import looks
from miluan.knowledge import visit
from miluan.llm import llm_pool

# 长期记忆只沉淀她自己的结论和倾向：不存原话、不存风化等级、不存刻痕当时的状态。
# 来源只留刻痕锚点（topic:xxx）当活链接；刻痕现在是什么样，永远由刻痕自己现算。
MEMORY_PATH = paths.MEMORY_PATH
MEMORY_LOCK = paths.lock_path("memory")
LOCK_WAIT_SECONDS = 10

DAY_MS = 24 * 60 * 60 * 1000
TOPIC_WINDOW = 10 * 60 * 1000
TOPIC_SIMILARITY = 0.18
KEEP_TABLE = [0.2, 0.3, 0.45, 0.6, 0.7, 0.8, 0.9]

MAX_ITEMS = 60
MAX_STATEMENT_CHARS = 70
MAX_OPS = 5
CANDIDATE_LIMIT = 8
MAX_DIGEST_CHARS = 600

KINDS = ("self", "relation", "preference", "habit", "belief")
KIND_LABELS = {
    "self": "关于自己",
    "relation": "关于我们",
    "preference": "偏好",
    "habit": "习惯",
    "belief": "看法",
}
_QUOTES = "「」『』“”\"'"

TITLE_PATH = paths.TOPIC_TITLES_PATH

_WORD_RE = re.compile(r"^[\u4e00-\u9fa5]+$")
_SPACE_RE = re.compile(r"\s+")

log = logging.getLogger("long_memory")

SYSTEM_PROMPT = (
    "你是麋鸹的沉淀器官。你要把真正留下分量的经历，沉淀成她自己日后带着走的结论或倾向。"
    "只允许从三类材料里沉淀：①双方都留过话的 D3 刻痕；②旧话题归档后双方又重新看或说的回春刻痕；③同一主题在多段刻痕里反复出现。"
    "绝对规则：只写她自己内化后的一句抽象结论，用第一人称；不引用原话，不照抄对话句子，不写日期、时间、对话轮次，"
    "不写“风化”“D0/D1/D2/D3”“亮/暗”“当时状态”这些词，不描写刻痕保存得怎么样。"
    "记忆只回答“这件事最后把她变成了什么样”，不是那场对话的备份。"
    "已有条目里已经有同义的，就用 reinforce；旧结论被新经历修正了，就用 supersede 改写成新结论；确实不成立了才用 forget。"
    "只输出严格合法的 JSON，不要多余文字，格式："
    '{"ops":[{"op":"add","kind":"self|relation|preference|habit|belief","statement":"第一人称短句，四十字以内",'
    '"importance":3,"evidence":["topic:..."]}]}。'
    "reinforce / supersede / forget 必须带已有条目的 id；add / reinforce / supersede 必须带 evidence，"
    "evidence 只能填候选里给出的锚点，单条材料只有在标记为【可单独沉淀】时才能单独作依据，跨段复现至少给两个不同锚点。"
    "没有值得沉淀的就输出 {\"ops\":[]}。"
)


def _now() -> str:
    return now_iso()


def _ms(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return moment.timestamp() * 1000.0
    except ValueError:
        return None


def _earliest(values):
    best = None
    for value in values:
        stamp = _ms(value)
        if stamp is None:
            continue
        if best is None or stamp < best:
            best = stamp
    return best


def _clip(value, size: int) -> str:
    return _SPACE_RE.sub(" ", str(value or "")).strip()[:size]


def _new_id() -> str:
    return f"m_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}_{uuid.uuid4().hex[:6]}"


def _empty_memory() -> dict:
    return {"version": 1, "facts": [], "compile_backlog": [], "items": [], "seen": {}}


def _read_memory() -> dict:
    if not MEMORY_PATH.exists():
        return _empty_memory()
    try:
        data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("miluan_memory.json 解析失败，按空记忆处理")
        return _empty_memory()
    if not isinstance(data, dict):
        return _empty_memory()
    if not isinstance(data.get("items"), list):
        data["items"] = []
    if not isinstance(data.get("seen"), dict):
        data["seen"] = {}
    return data


@contextmanager
def _locked():
    lock = FileLock(str(MEMORY_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def _write_memory(data: dict) -> None:
    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(MEMORY_PATH.parent), prefix=".memory-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, MEMORY_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


def _title_map() -> dict:
    if not TITLE_PATH.exists():
        return {}
    try:
        data = json.loads(TITLE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = data.get("titles") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, value in raw.items():
        if isinstance(value, dict):
            out[str(key)] = str(value.get("title") or "").strip()
    return out


# ---------- 话题复原：与前端命线同一套硬窗口，只用来知道哪段刻痕现在是什么状态 ----------

def _words_of(text: str) -> list[str]:
    return [word for word in jieba.cut(str(text or "")) if _WORD_RE.match(word)]


def _turn_words(turn: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for text, weight in ((turn.get("userText") or "", 2), (turn.get("reply") or "", 1)):
        for word in _words_of(text):
            counts[word] = counts.get(word, 0) + weight
    return counts


def _document_freq(turns: list[dict]) -> dict[str, int]:
    freq: dict[str, int] = {}
    for turn in turns:
        for word in _turn_words(turn).keys():
            freq[word] = freq.get(word, 0) + 1
    return freq


def _word_weight(word: str, tf: int, df: dict[str, int], total: int) -> float:
    seen = df.get(word, 0)
    idf = math.log((total + 1) / (seen + 0.5))
    return tf * max(0.0, idf)


def _alike(a: dict[str, int], b: dict[str, int], df: dict[str, int], total: int) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for word, tf in a.items():
        weight = _word_weight(word, tf, df, total)
        na += weight * weight
        if word in b:
            dot += weight * _word_weight(word, b[word], df, total)
    for word, tf in b.items():
        weight = _word_weight(word, tf, df, total)
        nb += weight * weight
    if not na or not nb:
        return 0.0
    return dot / math.sqrt(na * nb)


def _build_turns(messages: list[dict], followups: list[dict]) -> list[dict]:
    followup_topic: dict[int, float] = {}
    for row in followups or []:
        at = _ms(row.get("ts"))
        topic_at = _ms(row.get("topic_ts"))
        if at is not None and topic_at is not None:
            followup_topic[int(at)] = topic_at

    turns: list[dict] = []
    current = None
    leading = None
    for index, message in enumerate(messages or []):
        time = _ms(message.get("ts"))
        if time is None:
            continue
        role = "user" if message.get("role") == "user" else "assistant"
        ts_raw = str(message.get("ts") or "")
        if role == "user":
            current = {
                "key": f"t{index}",
                "selfTalk": False,
                "user": message,
                "assistants": [],
                "startIndex": index,
                "startTs": ts_raw,
                "endTs": ts_raw,
                "start": time,
                "end": time,
                "topic": str(message.get("topic") or "").strip(),
                "userText": str(message.get("content") or ""),
            }
            turns.append(current)
            continue

        home = followup_topic.get(int(time))
        if home is not None:
            home_turn = next((turn for turn in turns if turn.get("user") and turn["start"] == home), None)
            if home_turn is not None:
                home_turn["assistants"].append(message)
                if time >= home_turn["end"]:
                    home_turn["end"] = time
                    home_turn["endTs"] = ts_raw
                continue

        owner = current
        if owner is None:
            if leading is None:
                leading = {
                    "key": f"s{index}",
                    "selfTalk": True,
                    "user": None,
                    "assistants": [],
                    "startIndex": index,
                    "startTs": ts_raw,
                    "endTs": ts_raw,
                    "start": time,
                    "end": time,
                    "topic": "",
                    "userText": "",
                }
                turns.append(leading)
            owner = leading
        owner["assistants"].append(message)
        if time >= owner["end"]:
            owner["end"] = time
            owner["endTs"] = ts_raw

    for turn in turns:
        turn["reply"] = "\n".join(str(row.get("content") or "") for row in turn["assistants"])
        turn["hasUser"] = bool(turn.get("user"))
        turn["durMin"] = max(1, round((turn["end"] - turn["start"]) / 60000)) if turn["hasUser"] else 0
    return turns


def _fallback_title(topic: dict) -> str:
    said = next((turn["userText"] for turn in topic["turns"] if turn.get("userText")), "")
    if not said:
        said = topic["turns"][0].get("reply", "") if topic["turns"] else ""
    head = re.split(r"[。！？!?\n]", str(said or "").strip())[0].strip()
    return "".join(list(head)[:12]) or "没起名的一段"


def _build_topics(turns: list[dict], titles: dict) -> list[dict]:
    df = _document_freq(turns)
    total = max(1, len(turns))
    topics: list[dict] = []
    current = None
    for turn in turns:
        stats = _turn_words(turn)
        picked = str(turn.get("topic") or "").strip()
        opening = bool(current and not any(item.get("userText") for item in current["turns"]))
        in_window = bool(current and turn["start"] - current["end"] <= TOPIC_WINDOW)
        merge = bool(
            current
            and (
                picked
                or opening
                or (in_window and _alike(stats, current["words"], df, total) >= TOPIC_SIMILARITY)
            )
        )
        if not merge:
            current = {
                "key": f"topic:{turn['startTs']}",
                "turns": [],
                "start": turn["start"],
                "end": turn["end"],
                "startTs": turn["startTs"],
                "endTs": turn["endTs"],
                "words": {},
                "picked": turn.get("topic") or "",
            }
            topics.append(current)
        current["turns"].append(turn)
        if turn.get("topic"):
            current["picked"] = turn["topic"]
        for word, count in stats.items():
            current["words"][word] = current["words"].get(word, 0) + count
        current["end"] = turn["end"]
        current["endTs"] = turn["endTs"]

    for topic in topics:
        topic["count"] = len(topic["turns"])
        topic["digest"] = "\n".join(
            "\n".join(part for part in (turn.get("userText"), turn.get("reply")) if part)
            for turn in topic["turns"]
        )[:MAX_DIGEST_CHARS]
        topic["title"] = str(titles.get(topic["key"]) or "").strip() or _fallback_title(topic)
    return topics


def _visits_for_topic(topic: dict, visits: list[dict]) -> list[dict]:
    stamps = {str(turn.get("startTs") or "") for turn in topic["turns"]}
    return [row for row in visits or [] if str(row.get("turn_ts") or "") in stamps]


def _judge_life(topic: dict, actions: dict, now_ms: float) -> dict:
    visits = _visits_for_topic(topic, actions["visits"])
    notes = [
        row
        for row in actions["notes"]
        if str(row.get("key") or "") == topic["key"] and str(row.get("text") or "").strip()
    ]
    gaze = (actions["gaze"] or {}).get(topic["key"]) or {}
    keeper_looks = max(0, int(gaze.get("n") or 0))
    gaze_first = _ms(gaze.get("first"))
    gaze_last = _ms(gaze.get("last"))

    her_look_rows = [row for row in visits if str(row.get("kind") or "") != "invite"]
    her_speak_rows = [row for row in visits if str(row.get("note") or "").strip()]
    note_times = [_ms(row.get("ts")) for row in notes]
    visit_times = [_ms(row.get("ts")) for row in visits]

    keeper_part = _earliest([gaze_first, *note_times])
    her_part = _earliest(visit_times)
    keeper_speak = _earliest(note_times)
    her_speak = _earliest([_ms(row.get("ts")) for row in her_speak_rows])

    keeper_times = [stamp for stamp in [gaze_first, gaze_last, *note_times] if stamp is not None]
    her_times = [stamp for stamp in visit_times if stamp is not None]
    keeper_latest = max(keeper_times) if keeper_times else None
    her_latest = max(her_times) if her_times else None
    last_action = max([stamp for stamp in [*keeper_times, *her_times] if stamp is not None], default=None)

    archived_at = topic["end"]
    level = 0
    reached_at = 0.0
    bright_until = archived_at + 3 * DAY_MS
    first_part = _earliest([keeper_part, her_part])
    if first_part is not None and first_part - archived_at <= 3 * DAY_MS:
        level = 1
        reached_at = first_part
        bright_until = first_part + 7 * DAY_MS
    if level >= 1 and keeper_part is not None and her_part is not None:
        both_at = max(keeper_part, her_part)
        if both_at - reached_at <= 7 * DAY_MS:
            level = 2
            reached_at = both_at
            bright_until = both_at + 30 * DAY_MS
    if level >= 2 and keeper_speak is not None and her_speak is not None:
        both_said = max(keeper_speak, her_speak)
        if both_said - reached_at <= 30 * DAY_MS:
            level = 3
            reached_at = both_said
            bright_until = float("inf")

    if level == 0:
        state = "dot"
    elif level == 3 or now_ms < bright_until:
        state = "bright"
    else:
        state = "dim"
    if level == 0:
        text_mode = "full" if now_ms < bright_until else "counts"
    elif level == 3 or state == "bright":
        text_mode = "full"
    else:
        text_mode = "degraded"

    return {
        "level": level,
        "state": state,
        "textMode": text_mode,
        "keepRatio": {
            "keeper": KEEP_TABLE[min(6, keeper_looks + 3 * (1 if notes else 0))],
            "her": KEEP_TABLE[min(6, len(her_look_rows) + 3 * (1 if her_speak_rows else 0))],
        },
        "keeperLatest": keeper_latest,
        "herLatest": her_latest,
        "lastAction": last_action,
        "actionSig": f"{keeper_looks}/{len(notes)}/{len(visits)}/{int(last_action or 0)}",
        "sentences": sum((1 if turn.get("user") else 0) + len(turn["assistants"]) for turn in topic["turns"]),
    }


def _eligible(topic: dict, life: dict) -> tuple[bool, str]:
    if life["level"] >= 3:
        return True, "d3"
    keeper_latest = life["keeperLatest"]
    her_latest = life["herLatest"]
    if (
        life["level"] >= 2
        and keeper_latest is not None
        and her_latest is not None
        and keeper_latest > topic["end"]
        and her_latest > topic["end"]
    ):
        return True, "revive"
    return False, ""


def _load_actions() -> dict:
    return {
        "gaze": (looks.read_looks(all_rows=True) or {}).get("gaps") or {},
        "visits": visit.read_visits(0),
        "notes": keeper_notes.read_notes(0),
    }


def _topic_keywords(topic: dict) -> set[str]:
    text = " ".join([topic.get("title") or "", topic.get("digest") or ""])
    words = [word for word in jieba.cut(text) if len(word.strip()) >= 2 and _WORD_RE.match(word)]
    counts: dict[str, int] = {}
    for word in words:
        counts[word] = counts.get(word, 0) + 1
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return {word for word, _ in ordered[:4]}


def _history() -> tuple[list[dict], list[dict]]:
    rows = chat_memory.read_all()
    turns = _build_turns(rows, followup.read_followups(0))
    topics = _build_topics(turns, _title_map())
    return turns, topics


def _load_json(text: str) -> dict | None:
    cleaned = re.sub(r"```(?:json)?", "", text or "").replace("```", "").strip()
    match = re.search(r"\{.*\}", cleaned, re.S)
    candidates = [cleaned]
    if match:
        candidates.append(match.group(0))
    for candidate in candidates:
        if not candidate:
            continue
        attempts = [
            candidate,
            re.sub(r'(?<!\\)"\s+(?=")', '", ', re.sub(r",\s*([\]}])", r"\1", candidate)),
        ]
        for attempt in attempts:
            try:
                data = json.loads(attempt)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                return data
    return None


def _clean_statement(value) -> str:
    text = _clip(value, MAX_STATEMENT_CHARS)
    if len(text) < 2:
        return ""
    if any(mark in text for mark in _QUOTES):
        return ""
    if re.search(r"D[0-3]|风化|当时状态|暗点|留痕等级", text):
        return ""
    return text


def _clean_evidence(value, candidates: dict[str, dict], eligible: set[str]) -> list[str]:
    if not isinstance(value, list):
        return []
    anchors = []
    for item in value:
        key = str(item or "").strip()
        if key in candidates and key not in anchors:
            anchors.append(key)
    if not anchors:
        return []
    if len(anchors) == 1 and anchors[0] not in eligible:
        return []
    if len(anchors) >= 2 and len(set(anchors)) < 2:
        return []
    return anchors


def _apply_ops(data: dict, ops: list[dict], candidates: dict[str, dict], eligible: set[str], now_text: str) -> dict:
    items = [row for row in data.get("items") or [] if isinstance(row, dict)]
    by_id = {str(row.get("id") or ""): row for row in items}
    stats = {"add": 0, "reinforce": 0, "supersede": 0, "forget": 0, "rejected": 0}

    for op in ops[:MAX_OPS]:
        if not isinstance(op, dict):
            continue
        name = str(op.get("op") or "").strip().lower()
        if name == "forget":
            target = by_id.get(str(op.get("id") or ""))
            if not target:
                stats["rejected"] += 1
                continue
            items = [row for row in items if row is not target]
            by_id.pop(str(target.get("id") or ""), None)
            stats["forget"] += 1
            continue

        evidence = _clean_evidence(op.get("evidence"), candidates, eligible)
        if not evidence:
            stats["rejected"] += 1
            continue

        if name == "add":
            statement = _clean_statement(op.get("statement"))
            kind = str(op.get("kind") or "self").strip().lower()
            if not statement or kind not in KINDS:
                stats["rejected"] += 1
                continue
            if any(row.get("statement") == statement for row in items):
                stats["rejected"] += 1
                continue
            try:
                importance = max(1, min(5, int(op.get("importance") or 3)))
            except (TypeError, ValueError):
                importance = 3
            row = {
                "id": _new_id(),
                "kind": kind,
                "statement": statement,
                "importance": importance,
                "stability": min(90, 30 + importance * 10),
                "created_ts": now_text,
                "updated_ts": now_text,
                "last_reinforced_ts": now_text,
                "reinforce_count": 1,
                "evidence": evidence,
            }
            items.append(row)
            by_id[row["id"]] = row
            stats["add"] += 1
            continue

        if name in {"reinforce", "supersede"}:
            target = by_id.get(str(op.get("id") or ""))
            if not target:
                stats["rejected"] += 1
                continue
            if name == "supersede":
                statement = _clean_statement(op.get("statement"))
                kind = str(op.get("kind") or target.get("kind") or "self").strip().lower()
                if not statement or kind not in KINDS:
                    stats["rejected"] += 1
                    continue
                target["statement"] = statement
                target["kind"] = kind
                try:
                    importance = max(1, min(5, int(op.get("importance") or target.get("importance") or 3)))
                except (TypeError, ValueError):
                    importance = int(target.get("importance") or 3)
                target["importance"] = importance
                target["stability"] = max(20, min(95, int(target.get("stability") or 40) - 5))
                stats["supersede"] += 1
            else:
                target["stability"] = min(100, int(target.get("stability") or 40) + 8 + int(target.get("importance") or 3))
                stats["reinforce"] += 1
            target["updated_ts"] = now_text
            target["last_reinforced_ts"] = now_text
            target["reinforce_count"] = int(target.get("reinforce_count") or 1) + 1
            evidence_all = list(target.get("evidence") or [])
            for anchor in evidence:
                if anchor not in evidence_all:
                    evidence_all.append(anchor)
            target["evidence"] = evidence_all[:12]
            continue

        stats["rejected"] += 1

    data["items"] = items[-MAX_ITEMS:]
    return stats


def _effective_stability(item: dict, now_ms: float) -> int:
    base = max(0, min(100, int(item.get("stability") or 0)))
    last = _ms(item.get("last_reinforced_ts") or item.get("updated_ts"))
    if last is None:
        return base
    grace = 7 + int(item.get("importance") or 3) * 4
    days = max(0.0, (now_ms - last) / DAY_MS)
    return int(max(0, round(base - max(0.0, days - grace))))


def _build_listing(candidates: list[dict], lives: dict[str, dict], eligible: set[str], recurring: set[str]) -> str:
    blocks = []
    for topic in candidates:
        key = topic["key"]
        marks = []
        if key in eligible:
            marks.append("可单独沉淀")
        if key in recurring:
            marks.append("跨段复现")
        tag = "、".join(marks) if marks else "仅作复现参照"
        blocks.append(
            f"锚点：{key}｜标题：{_clip(topic['title'], 24)}｜【{tag}】\n"
            f"{_clip(topic['digest'], 520)}"
        )
    return "\n\n".join(blocks)


def _existing_listing(items: list[dict]) -> str:
    if not items:
        return "（暂无）"
    lines = []
    for row in items[-24:]:
        lines.append(
            f"- {row.get('id')}｜{row.get('kind')}｜重要 {row.get('importance')}｜稳固 {row.get('stability')}｜{row.get('statement')}"
        )
    return "\n".join(lines)


def _decay_all(data: dict, now_ms: float) -> None:
    for row in data.get("items") or []:
        if isinstance(row, dict):
            row["stability_now"] = _effective_stability(row, now_ms)


def view() -> dict | None:
    """给接口读的形状：附带实时稳固度，不落盘。"""
    if not MEMORY_PATH.exists():
        return None
    data = _read_memory()
    now_ms = datetime.now().astimezone().timestamp() * 1000.0
    _decay_all(data, now_ms)
    items = [row for row in data.get("items") or [] if isinstance(row, dict)]
    items.sort(key=lambda row: (int(row.get("stability_now") or 0), int(row.get("importance") or 0)), reverse=True)
    data["items"] = items
    return data


def prompt_note(limit: int = 6) -> str:
    """给提示词用：只给她沉淀下来的结论，不带来源锚点和风化信息。"""
    data = view()
    if not data:
        return ""
    items = [row for row in data.get("items") or [] if int(row.get("stability_now") or 0) >= 15]
    lines = [str(row.get("statement") or "").strip() for row in items[: max(1, int(limit))]]
    return "；".join(line for line in lines if line)


def run(dry_run: bool = False) -> dict:
    now = datetime.now().astimezone()
    now_ms = now.timestamp() * 1000.0
    data = _read_memory()
    _decay_all(data, now_ms)
    items = [row for row in data.get("items") or [] if isinstance(row, dict)]
    seen = data.get("seen") if isinstance(data.get("seen"), dict) else {}

    turns, topics = _history()
    if not turns or not topics:
        return {"step": "memory", "detail": "还没有可沉淀的经历", "raw": {"changed": 0}}

    past = [topic for topic in topics if not (topic is topics[-1] and now_ms - topic["end"] < TOPIC_WINDOW)]
    actions = _load_actions()
    lives = {topic["key"]: _judge_life(topic, actions, now_ms) for topic in past}
    eligible = {topic["key"] for topic in past if _eligible(topic, lives[topic["key"]])[0]}

    keyword_map = {topic["key"]: _topic_keywords(topic) for topic in past}
    recurring: set[str] = set()
    for key, words in keyword_map.items():
        for other_key, other_words in keyword_map.items():
            if other_key != key and words & other_words:
                recurring.add(key)
                break

    fresh_eligible = [
        topic for topic in past if topic["key"] in eligible and seen.get(topic["key"]) != lives[topic["key"]]["actionSig"]
    ]
    fresh_recurring = [
        topic for topic in past if topic["key"] in recurring and seen.get(topic["key"]) != lives[topic["key"]]["actionSig"]
    ]
    if not fresh_eligible and not fresh_recurring:
        return {"step": "memory", "detail": "没有新沉淀的刻痕", "raw": {"changed": 0}}

    # 候选：所有新鲜触发项 + 最近的普通刻痕，最多 CANDIDATE_LIMIT 段；跨段复现要能看见另一段
    chosen: dict[str, dict] = {}
    for topic in [*fresh_eligible, *fresh_recurring]:
        chosen[topic["key"]] = topic
    for topic in reversed(past):
        if len(chosen) >= CANDIDATE_LIMIT:
            break
        chosen.setdefault(topic["key"], topic)
    candidates = [topic for topic in past if topic["key"] in chosen][-CANDIDATE_LIMIT:]

    if dry_run:
        return {
            "step": "memory",
            "detail": f"dry-run：有 {len(fresh_eligible)} 段可沉淀、{len(fresh_recurring)} 段复现",
            "raw": {"changed": 0, "candidates": len(candidates)},
        }

    listing = _build_listing(candidates, lives, eligible, recurring)
    prompt = (
        f"候选刻痕（对话只供本次阅读，绝不原样写入记忆）：\n{listing}\n\n"
        f"已有长期记忆：\n{_existing_listing(items)}\n\n"
        "请只输出 JSON。"
    )
    try:
        raw = llm_pool.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
        )
    except Exception as exc:
        log.warning("记忆沉淀调用失败：%s", exc)
        return {"step": "memory", "detail": f"沉淀失败：{exc}", "raw": {"changed": 0}}

    parsed = _load_json(raw)
    if parsed is None:
        log.warning("记忆沉淀结果不是合法 JSON")
        return {"step": "memory", "detail": "沉淀结果解析失败", "raw": {"changed": 0}}

    ops = parsed.get("ops") if isinstance(parsed.get("ops"), list) else []
    with _locked():
        latest = _read_memory()
        if not isinstance(latest.get("items"), list):
            latest["items"] = []
        if not isinstance(latest.get("seen"), dict):
            latest["seen"] = {}
        shown = {topic["key"]: topic for topic in candidates}
        stats = _apply_ops(latest, ops, shown, eligible, now.isoformat(timespec="seconds"))
        # 这次看过的候选都记下动作指纹；有新动作才会再触发，不记风化等级
        for topic in candidates:
            latest["seen"][topic["key"]] = lives[topic["key"]]["actionSig"]
        # 防止重复铺过来的旧键无限膨胀
        keys = set(latest["seen"])
        alive = {topic["key"] for topic in topics}
        for key in keys - alive:
            latest["seen"].pop(key, None)
        latest["updated_ts"] = _now()
        _write_memory(latest)

    changed = stats["add"] + stats["reinforce"] + stats["supersede"] + stats["forget"]
    detail = (
        f"沉淀 {stats['add']} 条、加固 {stats['reinforce']} 条、改写 {stats['supersede']} 条、忘掉 {stats['forget']} 条"
        if changed
        else "这次没有需要沉淀的"
    )
    return {
        "step": "memory",
        "detail": detail,
        "raw": {"changed": changed, **stats, "candidates": len(candidates)},
    }

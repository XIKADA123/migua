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
from miluan.core import stats_rules
from miluan.core.progress_store import now_iso
from miluan.knowledge.voice import PERSONA
from miluan.llm import llm_pool

# 回答账本：养育人回应她问过的问题，一题只收一条；更正挂成新条，旧条不删只留痕
ANSWERS_PATH = paths.ANSWERS_PATH
ANSWERS_LOCK = paths.lock_path("answers")
MEMORY_PATH = paths.MEMORY_PATH
MEMORY_LOCK = paths.lock_path("memory")
LOCK_WAIT_SECONDS = 10

MAX_ANSWER_CHARS = 200
MAX_PENDING = 5
MAX_READ = 200
# 不超过这个长度才进「旧简」；更长的只记待编，二期再接正文流程
LAND_CHARS = 120
MAX_FACTS = 60
MAX_COMPILE_BACKLOG = 20

STATUS_PENDING = "pending"
STATUS_READ = "read"
STATUS_WITHDRAWN = "withdrawn"
STATUS_SUPERSEDED = "superseded"
STATUS_DISPUTED = "disputed"

KIND_ANSWER = "answer"
KIND_REVISION = "revision"

_SPACE_RE = re.compile(r"\s+")
log = logging.getLogger("answers")


def _empty() -> dict:
    return {"version": 1, "answers": []}


def _new_id() -> str:
    return f"a_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}_{uuid.uuid4().hex[:6]}"


def _clip(value, size: int) -> str:
    return _SPACE_RE.sub(" ", str(value or "")).strip()[:size]


def _read() -> dict:
    if not ANSWERS_PATH.exists():
        return _empty()
    try:
        data = json.loads(ANSWERS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("answers.json 解析失败，按空账本处理")
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("answers"), list):
        log.warning("answers.json 结构不对，按空账本处理")
        return _empty()
    return data


def _write(data: dict) -> None:
    ANSWERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(ANSWERS_PATH.parent), prefix=".answers-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, ANSWERS_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


@contextmanager
def _locked():
    lock = FileLock(str(ANSWERS_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def load() -> list[dict]:
    with _locked():
        return list(_read().get("answers") or [])


def list_all(limit: int = MAX_READ) -> list[dict]:
    rows = load()
    if int(limit) <= 0:
        return rows
    return rows[-max(1, min(MAX_READ, int(limit))):]


def get(answer_id: str) -> dict | None:
    return next((row for row in load() if row.get("id") == answer_id), None)


def pending() -> list[dict]:
    return [row for row in load() if row.get("status") == STATUS_PENDING]


def _find(rows: list[dict], answer_id: str) -> dict | None:
    return next((row for row in rows if row.get("id") == answer_id), None)


def _answered(rows: list[dict], topic: str, query: str, question_id: str | None = None) -> bool:
    """撤回和被更正过的不算答过，剩下 pending/read 的才算。有 question_id 就按它精确去重。"""
    for row in rows:
        if row.get("kind") != KIND_ANSWER:
            continue
        if question_id and row.get("question_id") == question_id:
            if row.get("status") in (STATUS_PENDING, STATUS_READ, STATUS_DISPUTED):
                return True
            continue
        if row.get("topic") != topic or row.get("query") != query:
            continue
        if row.get("status") in (STATUS_PENDING, STATUS_READ, STATUS_DISPUTED):
            return True
    return False


def add(topic: str, query: str, answer: str, *, round_no: int = 0, question_id: str | None = None) -> dict:
    clean = _clip(answer, MAX_ANSWER_CHARS)
    if not clean:
        return {"ok": False, "error": "回答不能为空"}
    topic = _clip(topic, 120)
    query = _clip(query, 120)
    if not query:
        return {"ok": False, "error": "得先有她问过的那句话"}
    with _locked():
        data = _read()
        rows = data.get("answers") or []
        if _answered(rows, topic, query, question_id):
            return {"ok": False, "error": "这题已经答过了，要改就点更正"}
        if sum(1 for row in rows if row.get("status") == STATUS_PENDING) >= MAX_PENDING:
            return {"ok": False, "error": f"还有 {MAX_PENDING} 条没被她读到，等等再答"}
        record = {
            "id": _new_id(),
            "kind": KIND_ANSWER,
            "topic": topic,
            "query": query,
            "question_id": question_id,
            "answer": clean,
            "status": STATUS_PENDING,
            "revise_of": None,
            "superseded_by": None,
            "disputed_by": None,
            "verdict": None,
            "belief": None,
            "trust_delta": 0,
            "reply": "",
            "landed": None,
            "note": "",
            "round": int(round_no or 0),
            "ts": now_iso(),
            "read_ts": None,
        }
        rows.append(record)
        data["answers"] = rows
        _write(data)
    log.info("收下回答：%s → %s", query, clean[:30])
    return {"ok": True, "answer": record}


def mark(answer_id: str, status: str | None = None, **fields) -> dict | None:
    with _locked():
        data = _read()
        row = _find(data.get("answers") or [], answer_id)
        if row is None:
            return None
        if status:
            row["status"] = status
        for key, value in fields.items():
            row[key] = value
        _write(data)
        return dict(row)


def withdraw(answer_id: str) -> dict:
    """她还没读到才能撤回；撤回后这道题可以重新答。"""
    with _locked():
        data = _read()
        row = _find(data.get("answers") or [], answer_id)
        if row is None:
            return {"ok": False, "error": "账本里没有这条"}
        if row.get("status") != STATUS_PENDING:
            return {"ok": False, "error": "她已经读过了，撤不回来，只能更正"}
        row["status"] = STATUS_WITHDRAWN
        _write(data)
        return {"ok": True, "answer": dict(row)}


def revise(old_id: str, answer: str, *, round_no: int = 0) -> dict:
    """更正也是新条：旧条等判定出来再决定划掉还是留原样。"""
    clean = _clip(answer, MAX_ANSWER_CHARS)
    if not clean:
        return {"ok": False, "error": "新说法不能为空"}
    with _locked():
        data = _read()
        rows = data.get("answers") or []
        old = _find(rows, old_id)
        if old is None:
            return {"ok": False, "error": "账本里没有这条回答"}
        if old.get("status") not in (STATUS_READ, STATUS_DISPUTED):
            return {"ok": False, "error": "她还没读过这条，先撤回再重答"}
        if any(
            row.get("kind") == KIND_REVISION and row.get("revise_of") == old_id and row.get("status") == STATUS_PENDING
            for row in rows
        ):
            return {"ok": False, "error": "上一条更正她还没看，等等"}
        record = {
            "id": _new_id(),
            "kind": KIND_REVISION,
            "topic": old.get("topic") or "",
            "query": old.get("query") or "",
            "question_id": old.get("question_id"),
            "answer": clean,
            "status": STATUS_PENDING,
            "revise_of": old_id,
            "superseded_by": None,
            "disputed_by": None,
            "verdict": None,
            "belief": None,
            "trust_delta": 0,
            "reply": "",
            "landed": None,
            "note": "",
            "round": int(round_no or 0),
            "ts": now_iso(),
            "read_ts": None,
        }
        rows.append(record)
        data["answers"] = rows
        _write(data)
    log.info("收下更正：%s → %s", old_id, clean[:30])
    return {"ok": True, "answer": record}


def revisions_on(topic: str, exclude_id: str = "") -> int:
    """同一主题改过几次：第二次更正扣得更狠。"""
    count = 0
    for row in load():
        if row.get("kind") != KIND_REVISION:
            continue
        if row.get("topic") != topic or row.get("id") == exclude_id:
            continue
        if row.get("status") == STATUS_WITHDRAWN:
            continue
        count += 1
    return count


def belief_of(trust: int) -> str:
    if int(trust) >= 65:
        return "believe"
    if int(trust) <= 35:
        return "doubt"
    return "unsure"


def _read_memory() -> dict:
    if not MEMORY_PATH.exists():
        return {"version": 1, "facts": [], "compile_backlog": []}
    try:
        data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("miluan_memory.json 解析失败，按空记忆处理")
        return {"version": 1, "facts": [], "compile_backlog": []}
    return data if isinstance(data, dict) else {"version": 1, "facts": [], "compile_backlog": []}


def _write_memory(data: dict) -> None:
    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(MEMORY_LOCK), timeout=LOCK_WAIT_SECONDS):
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


def land(record: dict, round_no: int = 0, confidence: str = "确证") -> str:
    """落地：定信的进旧简算确证，将信将疑的也留一条但标「存疑」；长的进待编。"""
    text = _clip(record.get("answer"), MAX_ANSWER_CHARS)
    if not text:
        return ""
    data = _read_memory()
    entry = {
        "text": text,
        "topic": record.get("topic") or "",
        "query": record.get("query") or "",
        "question_id": record.get("question_id"),
        "source": "据养育人说",
        "confidence": confidence,
        "answer_id": record.get("id"),
        "round": int(round_no or 0),
        "ts": now_iso(),
    }
    if len(text) <= LAND_CHARS:
        facts = [row for row in data.get("facts") or [] if isinstance(row, dict)]
        facts.append(entry)
        data["facts"] = facts[-MAX_FACTS:]
        data["updated_ts"] = entry["ts"]
        _write_memory(data)
        return "memory"
    backlog = [row for row in data.get("compile_backlog") or [] if isinstance(row, dict)]
    backlog.append(entry)
    data["compile_backlog"] = backlog[-MAX_COMPILE_BACKLOG:]
    data["updated_ts"] = entry["ts"]
    _write_memory(data)
    return "compile_backlog"


def memory_facts() -> list[dict]:
    return [row for row in _read_memory().get("facts") or [] if isinstance(row, dict)]


def backlog_entries(limit: int = 0) -> list[dict]:
    """太长的回答只记在这，等编译器官把它编成知识页。"""
    rows = [row for row in _read_memory().get("compile_backlog") or [] if isinstance(row, dict)]
    if limit and int(limit) > 0:
        return rows[-int(limit):]
    return rows


def drop_backlog(answer_ids) -> int:
    """编成页之后从待编里拿掉；按 answer_id 精确删，不动别的。"""
    keys = {str(item) for item in (answer_ids or []) if item}
    if not keys:
        return 0
    data = _read_memory()
    backlog = [row for row in data.get("compile_backlog") or [] if isinstance(row, dict)]
    keep = [row for row in backlog if str(row.get("answer_id") or "") not in keys]
    removed = len(backlog) - len(keep)
    if not removed:
        return 0
    data["compile_backlog"] = keep
    data["updated_ts"] = now_iso()
    _write_memory(data)
    return removed


def drop_landed(answer_id: str) -> int:
    """改口被接受：旧说法从旧简和待编里都撤掉，只留她认下的新说法。"""
    key = str(answer_id or "")
    if not key:
        return 0
    data = _read_memory()
    facts = [row for row in data.get("facts") or [] if isinstance(row, dict)]
    backlog = [row for row in data.get("compile_backlog") or [] if isinstance(row, dict)]
    keep_facts = [row for row in facts if str(row.get("answer_id") or "") != key]
    keep_backlog = [row for row in backlog if str(row.get("answer_id") or "") != key]
    removed = (len(facts) - len(keep_facts)) + (len(backlog) - len(keep_backlog))
    if not removed:
        return 0
    data["facts"] = keep_facts
    data["compile_backlog"] = keep_backlog
    data["updated_ts"] = now_iso()
    _write_memory(data)
    return removed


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


JUDGE_PROMPT = (
    PERSONA
    + "\n养育人回答了你之前问过的那个问题。"
    "先判断这回答靠不靠得住：strong 是有依据、说得具体；"
    "weak 是随口一句、听着像猜；absurd 是跟你知道的对不上、明显不对。"
    "再说一句你的反应，二十字以内：别道谢、别客套、别复述他的原话；"
    "这句是你当面回养育人的，称呼他用「你」，别用「他」。"
    "信不深就追问一句，听不下去就直说。"
    "这句话对你有多重，决定你多当真：重的（问到你身上、你俩之间的事）认真掂、回得短而实；"
    "轻的（随口一问）可以只应一声，别摆出审问的架势。"
    '只输出 JSON，示例只给格式：{"verdict": "weak", "reply": "……"}'
    "别把示例或字段说明抄进去。"
)

REVISE_PROMPT = (
    PERSONA
    + "\n养育人来更正他上次的说法。"
    "你自己判断怎么接：accept 是新说法更具体、能对上，你改；"
    "resist 是你更信原来那条；unsure 是两边都说得通，先并列挂着。"
    "再说一句二十字以内的话：这句是你当面回养育人的，称呼他用「你」，别用「他」；"
    "resist 时用一句类似「你上次不是这么说的」。"
    '只输出 JSON，示例只给格式：{"attitude": "resist", "reply": "……"}'
    "别把示例或字段说明抄进去。"
)

VERDICTS = ("strong", "weak", "absurd")
ATTITUDES = ("accept", "resist", "unsure")
_BASE_TRUST = {"strong": 6, "weak": 2, "absurd": -3}
# 1 轻 / 2 中 / 3 重：重量只改她记得多深，不在界面上标出来
_WEIGHT_FACTOR = {1: 0.5, 2: 1.0, 3: 1.6}


def trust_delta(verdict: str, personality: dict, weight: int = 2) -> int:
    """开放高的加分多，固执高的加分少、扣分多；单条封顶 ±6。
    分量轻的话她不当回事（半分），分量重的话记很久（一点六倍）。"""
    base = _BASE_TRUST.get(str(verdict or ""))
    if not base:
        return 0
    openness = int((personality or {}).get("openness") or 0)
    stubborn = int((personality or {}).get("stubbornness") or 0)
    if base > 0:
        value = base * (1 + openness / 200) * (1 - stubborn / 250)
    else:
        value = base * (1 + stubborn / 200) * (1 - openness / 250)
    value = int(value + 0.5) if value >= 0 else int(value - 0.5)
    # 分量越重，信或不信都记得更久；轻的只当顺口一问
    level = int(weight or 2)
    value = int(value * _WEIGHT_FACTOR.get(level, 1.0))
    # 重的话能顶到比平常更远一点，不然「很重」和「一般」在她那儿没差别
    limit = stats_rules.TRUST_MAX_DELTA + (2 if level >= 3 else 0)
    return max(-limit, min(limit, value))


def _chat(messages: list[dict]) -> dict | None:
    raw = llm_pool.chat(messages, temperature=0.8)
    return _load_json(raw)


def _wiki_gist(text: str, limit: int = 180) -> str:
    lines = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("- http") or s.startswith("来源"):
            continue
        s = re.sub(r"^[-*]\s*", "", s)
        if s:
            lines.append(s)
    return "；".join(lines)[:limit]


def known_context(topic: str, max_facts: int = 3, max_pages: int = 2) -> str:
    """她对这个话题已经知道的：旧简里记下的 + 自己编的页，判读时对照用，免得盲判。"""
    key = _clip(topic, 60)
    if not key:
        return ""
    lines = []
    for row in _read_memory().get("facts") or []:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "")
        if key in text or key in str(row.get("topic") or ""):
            src = row.get("source") or "旧简"
            query = str(row.get("query") or "").strip()
            asked = f"你问过「{_clip(query, 60)}」，" if query else ""
            lines.append(f"- {src}：{asked}{_clip(text, 180)}")
        if len(lines) >= max_facts:
            break
    if paths.WIKI_DIR.exists():
        pages = sorted(paths.WIKI_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        matched = 0
        for path in pages:
            if matched >= max_pages:
                break
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            title = ""
            for line in text.splitlines():
                if line.startswith("# "):
                    title = line[2:].strip()
                    break
            if title and key in title:
                lines.append(f"- 自己编的《{title}》：{_wiki_gist(text)}")
                matched += 1
    return "\n".join(lines)


def judge_answer(record: dict, state: dict) -> dict | None:
    from miluan.knowledge import questions

    recent = []
    try:
        recent = questions.recent_thread(limit_questions=5, limit_chat=0, limit_facts=0)
    except Exception:
        recent = []
    # 这句话在她心里有多重：轻的随口问问，重的问到她身上、你俩之间的事
    weight = 2
    try:
        weight = questions.weight_of(questions.get(str(record.get("question_id") or "")) or {})
    except Exception:
        weight = 2
    payload = {
        "你问的": record.get("query"),
        "话题": record.get("topic"),
        "这句话对你有多重（1 轻 2 中 3 重）": weight,
        "你答的": record.get("answer"),
        "你最近问过和答过的（别断了这条线）": recent or ["（没有）"],
        "你已经知道的相关内容": known_context(record.get("topic") or "") or "（还没有相关的）",
        "你现在对他的信任": stats_rules.trust_of(state),
        "你的性格": state.get("personality") or {},
    }
    data = _chat(
        [
            {"role": "system", "content": JUDGE_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
    )
    if not data:
        return None
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in VERDICTS:
        return None
    return {"verdict": verdict, "reply": _clip(data.get("reply"), 40)}


def judge_revision(record: dict, old: dict, state: dict) -> dict | None:
    days = 0.0
    try:
        if old.get("read_ts"):
            days = max(
                0.0,
                (datetime.now().astimezone() - datetime.fromisoformat(str(old["read_ts"]))).total_seconds() / 86400,
            )
    except ValueError:
        days = 0.0
    payload = {
        "你问的": record.get("query"),
        "你上次说的": old.get("answer"),
        "你信了多久（天）": round(days, 1),
        "旧说法进没进你的记忆": bool(old.get("landed")),
        "你现在改口的": record.get("answer"),
        "你现在对他的信任": stats_rules.trust_of(state),
        "你的性格": state.get("personality") or {},
    }
    data = _chat(
        [
            {"role": "system", "content": REVISE_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
    )
    if not data:
        return None
    attitude = str(data.get("attitude") or "").strip().lower()
    if attitude not in ATTITUDES:
        return None
    return {"attitude": attitude, "reply": _clip(data.get("reply"), 40)}


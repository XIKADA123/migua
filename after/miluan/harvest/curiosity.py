from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime

import yaml

from miluan.core import paths
from miluan.core import specialty
from miluan.llm import llm_pool

CURIOSITY_PATH = paths.CURIOSITY_PATH
# 每轮觅食前跑一次，念头写进 curiosity.jsonl，前端据它显示“在找什么”，模型不可用就退回知识页关键词
DEFAULT_MAX_QUERIES = 3
MAX_RECENT_THOUGHTS = 5

SYSTEM = (
    "你是麋鸹，一只靠收集信息慢慢长大的小兽。"
    "现在要说出你此刻真正好奇的事，并把它变成能直接丢进搜索框的词。"
    "只输出 JSON，不要解释；下面示例只给格式，内容必须换成你自己此刻真正想的："
    '{"thought":"翻到一半卡住了，那个词还没弄明白",'
    '"interests":[{"topic":"向量检索怎么找近邻","query":"向量检索 近邻搜索","why":"最近总看到"}]}'
    "thought 是一句心里话，四十字以内；不要写“第一人称的念头”“心里的想法”这类说明文字，"
    "也不要把字段名、字数要求、示例原话抄进内容里。"
    "约束：thought、topic、why 用中文；query 必须和 topic 同语言——"
    "中文问题给 2-6 个中文词，只有 topic 本身是英文技术名词时才给英文 query；"
    "不要整句提问，给能直接丢进搜索框的关键词；"
    "不要和已知关键词重复；最多 3 条；实在没有新兴趣就返回空数组。"
)

log = logging.getLogger("curiosity")
_FENCE_RE = re.compile(r"```(?:json)?")
_JSON_RE = re.compile(r"\{[\s\S]*\}")
# 退回关键词时的可用性过滤：release/26.3 这类碎片当问题扔进检索只会浪费配额
_GENERIC = {"release", "news", "update", "blog", "post", "article", "weekly", "日报", "周报"}
_FRAGMENT_RE = re.compile(r"^[\d.\-_/]+$")


def _usable(word: str) -> bool:
    text = word.strip()
    if len(text) < 4 or text.lower() in _GENERIC or _FRAGMENT_RE.match(text):
        return False
    return any(char.isalpha() for char in text)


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


def _text(value, limit: int = 160) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


# 模型偶尔把提示词里的“示例说明”当内容抄回来：念出来是机械的格式话，读到就当没有
_META_RE = re.compile(
    r"第一人称|一句(?:话)?的?念头|你此刻心里的想法|你的想法|心里的想法|"
    r"不超过[一二三四五六七八九十百\d]{1,4}字|想弄明白的问题|为什么想追|"
    r"^搜索词$|^留的话|^技术名词$|^编号或 ?0$"
)


def _clean_text(value, limit: int = 160) -> str:
    text = _text(value, limit)
    return "" if text and _META_RE.search(text) else text


def read_records(limit: int = 200) -> list[dict]:
    if not CURIOSITY_PATH.exists():
        return []
    rows = []
    for line in CURIOSITY_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(_sanitize(row))
    if int(limit) <= 0:
        return rows
    return rows[-max(1, int(limit)):]


def _sanitize(row: dict) -> dict:
    """读的时候顺手清掉早年抄进内容的格式话，页面和提示词都不再被它污染。"""
    row["thought"] = _clean_text(row.get("thought"), 200)
    clean = []
    for item in row.get("interests") or []:
        if not isinstance(item, dict):
            continue
        query = _clean_text(item.get("query"), 80)
        if not query:
            continue
        topic = _clean_text(item.get("topic"), 120) or query
        clean.append({"topic": topic, "query": query, "why": _clean_text(item.get("why"), 160)})
    if "interests" in row:
        row["interests"] = clean
    return row


def latest() -> dict | None:
    records = read_records(limit=1)
    return records[-1] if records else None


def recent_queries(limit: int = 30) -> set[str]:
    seen = set()
    for record in read_records(limit=limit):
        for item in record.get("interests") or []:
            query = _text(item.get("query"), 80).lower() if isinstance(item, dict) else ""
            if query:
                seen.add(query)
    return seen


def _append(record: dict, dry_run: bool = False) -> None:
    if dry_run:
        return
    CURIOSITY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CURIOSITY_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def append(record: dict) -> None:
    _append(record)


def recent_keywords(pages: int = 6, words: int = 10) -> list[str]:
    if not paths.WIKI_DIR.exists():
        return []
    files = sorted(paths.WIKI_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:pages]
    picked: list[str] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not text.startswith("---"):
            continue
        parts = text.split("---", 2)
        if len(parts) < 3:
            continue
        try:
            meta = yaml.safe_load(parts[1]) or {}
        except yaml.YAMLError:
            continue
        if not isinstance(meta, dict):
            continue
        for word in meta.get("search_keywords") or []:
            text_word = _text(word, 40)
            if text_word and text_word not in picked:
                picked.append(text_word)
    return picked[:words]


def _normalize(parsed: dict, max_queries: int, blocked: set[str], code_only: bool = False) -> tuple[str, list[dict]]:
    thought = _clean_text(parsed.get("thought"), 200)
    interests = []
    seen = set(blocked)
    for item in parsed.get("interests") or []:
        if not isinstance(item, dict):
            continue
        query = _clean_text(item.get("query"), 80)
        if not query or query.lower() in seen:
            continue
        topic = _clean_text(item.get("topic"), 120) or query
        why = _clean_text(item.get("why"), 160)
        # 定相期间只留下代码 / AI / 计算机方向的念头；模型跑题就过滤掉，交给兜底词
        if code_only and not specialty.matches(f"{topic} {query} {why}"):
            continue
        seen.add(query.lower())
        interests.append({"topic": topic, "query": query, "why": why})
        if len(interests) >= max_queries:
            break
    return thought, interests


def _fallback(keywords: list[str], blocked: set[str], max_queries: int, code_only: bool = False) -> tuple[str, list[dict]]:
    pool = specialty.seed_keywords(keywords) if code_only else keywords
    interests = []
    for word in pool:
        if not _usable(word) or word.lower() in blocked:
            continue
        interests.append({"topic": word, "query": word, "why": "最近看到过，但还没弄明白"})
        if len(interests) >= min(2, max_queries):
            break
    if interests:
        thought = "手头这些还没嚼透，再往深处翻翻。" if code_only else "还想把最近看到的东西弄明白一点。"
    else:
        thought = "暂时没有特别想追的东西。"
    return thought, interests


def propose(diet: dict, state: dict, round_no: int = 0, dry_run: bool = False) -> dict:
    cfg = diet.get("curiosity") if isinstance(diet, dict) else None
    cfg = cfg if isinstance(cfg, dict) else {}
    max_queries = max(1, int(cfg.get("max_queries", DEFAULT_MAX_QUERIES)))
    if not cfg.get("enabled", True):
        return {"thought": "", "interests": [], "fallback": True, "reason": "disabled"}

    keywords = recent_keywords()
    history = [
        _text(r.get("thought"), 120)
        for r in read_records(limit=12)
        if r.get("thought") and r.get("kind") not in {"visit", "invite", "invite_refused"}
    ]
    code_only = specialty.active()
    payload = {
        "round": round_no,
        "status": (state or {}).get("status"),
        "personality": (state or {}).get("personality"),
        "already_known": keywords,
        "recent_thoughts": history[-MAX_RECENT_THOUGHTS:],
    }
    if code_only:
        payload["specialty"] = {"name": specialty.NAME, "domain": specialty.DOMAIN}

    system = SYSTEM + ("\n" + specialty.prompt_hint() if code_only else "")
    raw = llm_pool.chat(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        temperature=0.85,
    )
    parsed = _load_json(raw)
    fallback = False
    if parsed:
        thought, interests = _normalize(parsed, max_queries, recent_queries(), code_only=code_only)
        # 模型没听专向约束、过滤后一条不剩：用领域兜底词，别让这一轮空转
        if code_only and not interests:
            thought, interests = _fallback(keywords, recent_queries(), max_queries, code_only=True)
            fallback = True
    else:
        thought, interests = _fallback(keywords, recent_queries(), max_queries, code_only=code_only)
        fallback = True

    record = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": int(round_no),
        "thought": thought,
        "interests": interests,
        "fallback": fallback,
    }
    if code_only:
        record["specialty"] = specialty.NAME
    _append(record, dry_run)
    if fallback:
        log.warning("好奇心退回关键词：%s", "、".join(i["query"] for i in interests) or "无")
    else:
        log.info("好奇心：%s｜%s", thought, "、".join(i["query"] for i in interests) or "无")
    return {**record, "reason": "fallback" if fallback else "model"}

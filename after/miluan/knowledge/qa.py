from __future__ import annotations

import logging
import queue
import re
import threading

import jieba

from miluan.core import config
from miluan.core import paths
from miluan.core import progress_store
from miluan.core import stats_rules
from miluan.knowledge import chat_memory
from miluan.knowledge import knowledge_store
from miluan.knowledge import voice
from miluan.llm import llm_pool
from miluan.knowledge.wiki_page import read_frontmatter, strip_frontmatter

WIKI_DIR = paths.WIKI_DIR

TOP_K = 3
QUEUE_MAXSIZE = 5
QUEUE_PUT_SECONDS = 5
ANSWER_WAIT_SECONDS = 90

EMPTY_QUESTION = "你还没开口呢，想聊什么？"

# 检索：按概念卡与关键词定位，判断结果交给 voice 开口
_MARK_RE = re.compile(r"^\s*(?:[-*•]|\d+[.、)])\s*", re.M)
_TAIL_PHRASES = (
    "希望对你有帮助", "还有什么想聊", "还有什么吗", "还有别的吗",
    "随时可以问我", "随时找我", "如果你愿意", "我可以帮你",
)
_LEAD_RE = re.compile(r"^(?:哦|嗯|啊|哎|唉|这个嘛|说起来)[，,、。：:\s]+")
_LABEL_RE = re.compile(r"^(?:好|差|答|回答)[：:]\s*")
_FILL_RE = re.compile(r"[，,]?\s*(?:嗯|哦|呃)[，,]\s*")
_RETRIEVAL_LEAD_RE = re.compile(
    r"^(?:我)?(?:(?:在)?(?:笔记|资料|知识库)(?:里|中)?)?"
    r"(?:(?:没|没有|没能|未能)(?:翻到|查到|找到|检索到)(?:到)?|没有)"
    r"(?:相关|对应|有关)?(?:的)?(?:笔记|资料|内容|信息|记录)?"
)


def tidy_reply(text: str, limit: int) -> str:
    text = _MARK_RE.sub("", str(text or "")).replace("**", "").replace("`", "")
    text = re.sub(r"[ \t]+", " ", text).strip()
    # 检索是内部动作，不能把“没翻到/没查到”这种工作记录当话说出来
    text = _RETRIEVAL_LEAD_RE.sub("没细看过", text).strip()
    text = _LEAD_RE.sub("", text).strip()
    text = _LABEL_RE.sub("", text).strip()
    text = re.sub(_FILL_RE, "，", text).strip("，, ")
    for tail in _TAIL_PHRASES:
        index = text.find(tail)
        if index > 0:
            text = text[:index].rstrip("，,、。 ")
    if len(text) <= limit:
        return text
    window = min(len(text), int(limit * 2))
    cut = max(text.rfind(mark, 0, window) for mark in "。！？!?\n")
    if cut > 0:
        return text[: cut + 1].strip()
    return text.strip()

log = logging.getLogger("qa")

TASKS: queue.Queue = queue.Queue(maxsize=QUEUE_MAXSIZE)
_worker_lock = threading.Lock()
_worker_started = False


def load_pages() -> list[dict]:
    pages = []
    if not WIKI_DIR.exists():
        return pages
    for path in sorted(WIKI_DIR.glob("*.md")):
        meta = read_frontmatter(path)
        raw_keywords = meta.get("search_keywords") or []
        if isinstance(raw_keywords, str):
            raw_keywords = [raw_keywords]
        keywords = [str(item).strip() for item in raw_keywords if str(item).strip()]
        try:
            confidence = float(meta.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        raw_links = meta.get("source_links") or []
        if isinstance(raw_links, str):
            raw_links = [raw_links]
        pages.append(
            {
                "slug": path.stem,
                "keywords": keywords,
                "confidence": max(0.0, min(1.0, confidence)),
                "last_updated": str(meta.get("last_updated") or ""),
                "body": strip_frontmatter(path.read_text(encoding="utf-8")).strip(),
                "source_links": [str(link).strip() for link in raw_links if str(link).strip()][:3],
            }
        )
    return pages


def query_words(question: str) -> list[str]:
    # 拆词就只拆词：哪些词值得拿去查，交给页面自身的命中率去筛，不拿名单挡
    words = []
    for word in jieba.cut(question):
        word = word.strip().lower()
        if len(word) >= 2 and word not in words:
            words.append(word)
    return words


def min_confidence() -> float:
    try:
        return float(config.load_diet()["compile"]["min_confidence"])
    except (KeyError, TypeError, ValueError):
        return 0.5


def rank_pages(pages: list[dict], question: str, threshold: float) -> list[dict]:
    # 读判决视图：先按概念卡/别名/关键词定位，定位不到再退回知识页关键词
    word_set = set(query_words(question))
    if not word_set:
        return []

    scored = []
    for page in pages or []:
        if page["confidence"] < threshold:
            continue
        hits = 0
        for keyword in page["keywords"]:
            key = keyword.lower()
            tokens = {token for token in jieba.cut(key) if token.strip()}
            if key in word_set or (tokens and tokens <= word_set):
                hits += 1
        if hits <= 0:
            continue
        scored.append({**page, "hits": hits, "weight": round(hits * page["confidence"], 3)})

    scored.sort(key=lambda page: (-page["weight"], -page["hits"], page["slug"]))
    return scored[:TOP_K]


def _context_query(question: str, topic: str, reply_to: str = "") -> str:
    rows = chat_memory.context()
    return " ".join([question, reply_to, topic] + [str(row["content"])[-80:] for row in rows[-6:]])


def pick_pages(question: str, topic: str = "", reply_to: str = "") -> list[dict]:
    # 只拿他真说到的东西去查：这句连一个词都拆不出来，就没必要翻旧页
    words = query_words(question)
    if not words:
        return []
    query = _context_query(question, topic, reply_to) if reply_to else question
    return rank_pages(load_pages(), query, min_confidence())


def pick_judgments(question: str, topic: str = "", reply_to: str = "", state: dict | None = None) -> list[dict]:
    """读认知账本的判决视图：按概念/别名/关键词定位，取相关槽位；定位不到就空手。"""
    probe = " ".join(part for part in (question, reply_to, topic) if str(part or "").strip())
    if not probe.strip():
        return []
    try:
        return knowledge_store.query(
            probe,
            base_dir=knowledge_store.knowledge_dir_for(WIKI_DIR),
            state=state,
            record=True,
        )
    except Exception:
        log.warning("判决策略读取失败，本轮不用判决视图", exc_info=True)
        return []


def build_messages(
    question: str,
    pages: list[dict],
    tone: str = "平常",
    history: list[dict] | None = None,
    topic: str = "",
    doing: str = "",
    loose: bool = False,
    reply_to: str = "",
    judgments: list[dict] | None = None,
) -> list[dict]:
    # tone/loose 只为兼容旧调用，真正的语气和字数由 voice 按状态与问句类型定
    return voice.build(question, pages, history, topic, reply_to, judgments=judgments)


def _sources(pages: list[dict], judgments: list[dict] | None = None) -> list[str]:
    sources = []
    for page in pages:
        for link in page["source_links"]:
            if link not in sources:
                sources.append(link)
    for item in judgments or []:
        for evidence in item.get("evidence") or []:
            source = str((evidence or {}).get("source") or "").strip()
            if source and source not in sources:
                sources.append(source)
    return sources


def _remember(question: str, text: str, *, topic: str = "", reply_to: str = "", reply_ts: str = "") -> None:
    """没能好好接上也要留痕：你那句照样记，她那句就记当场的回话，
    别一边把你的话弄丢、一边在她算完之后悄悄补一轮你根本没看见的对话。"""
    chat_memory.append("user", question, reply_to=reply_to, reply_ts=reply_ts, topic=topic)
    chat_memory.append("assistant", text)


def _answer(
    question: str,
    topic: str = "",
    reply_to: str = "",
    reply_ts: str = "",
    task: dict | None = None,
) -> dict:
    pages = pick_pages(question, topic, reply_to)
    judgments = pick_judgments(question, topic, reply_to)
    text = llm_pool.chat(
        voice.build(question, pages, chat_memory.context(), topic, reply_to, judgments=judgments),
        temperature=0.75,
    )
    if text and text != llm_pool.BUSY_REPLY:
        text = tidy_reply(text, voice.body_state()["limit"])
    else:
        text = llm_pool.BUSY_REPLY
    # 前端已经按“没发出去”收场（等超时），这条作废：算完也不补记
    if not (task and task.get("abandoned")):
        _remember(question, text, topic=topic, reply_to=reply_to, reply_ts=reply_ts)
    return {
        "answer": text,
        "sources": _sources(pages, judgments),
        "hits": sum(page["hits"] for page in pages) + len(judgments),
    }


def preview(question: str) -> dict:
    pages = rank_pages(load_pages(), question, min_confidence())
    judgments = pick_judgments(question)
    return {
        "answer": f"（dry-run）命中 {len(pages)} 页、{len(judgments)} 条判决，未调用模型。",
        "sources": _sources(pages, judgments),
        "hits": sum(page["hits"] for page in pages) + len(judgments),
    }


def _worker_loop() -> None:
    while True:
        task = TASKS.get()
        try:
            task["result"] = _answer(
                task["question"],
                task.get("topic", ""),
                task.get("reply_to", ""),
                task.get("reply_ts", ""),
                task,
            )
        except Exception:
            log.exception("问答执行失败")
            if not task.get("abandoned"):
                _remember(
                    task["question"],
                    llm_pool.BUSY_REPLY,
                    topic=task.get("topic", ""),
                    reply_to=task.get("reply_to", ""),
                    reply_ts=task.get("reply_ts", ""),
                )
            task["result"] = {"answer": llm_pool.BUSY_REPLY, "sources": [], "hits": 0}
        finally:
            task["done"].set()
            TASKS.task_done()


def _ensure_worker() -> None:
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        threading.Thread(target=_worker_loop, name="qa-worker", daemon=True).start()
        _worker_started = True


def _round_no() -> int:
    snapshot = progress_store.peek_progress() or {}
    try:
        return max(0, int(snapshot.get("round") or 0))
    except (TypeError, ValueError):
        return 0


def remember_unanswered(
    question: str, *, topic: str = "", reply_to: str = "", reply_ts: str = ""
) -> None:
    """这句最后没接住：话得留在记录里，她记一句没接上，别让它凭空消失。"""
    _remember(question, llm_pool.BUSY_REPLY, topic=topic, reply_to=reply_to, reply_ts=reply_ts)


def ask(
    question: str,
    dry_run: bool = False,
    wait_seconds: float | None = ANSWER_WAIT_SECONDS,
    topic: str = "",
    reply_to: str = "",
    reply_ts: str = "",
) -> dict:
    question = str(question or "").strip()
    topic = str(topic or "").strip()
    reply_to = str(reply_to or "").strip()
    if not question:
        return {"answer": EMPTY_QUESTION, "sources": [], "hits": 0}
    if dry_run:
        return preview(question)

    _ensure_worker()
    task = {
        "question": question,
        "topic": topic,
        "reply_to": reply_to,
        "reply_ts": str(reply_ts or "").strip(),
        "done": threading.Event(),
        "result": None,
    }
    try:
        TASKS.put(task, timeout=QUEUE_PUT_SECONDS)
    except queue.Full:
        text = "问题有点多，先等我喘口气。"
        _remember(question, text, topic=topic, reply_to=reply_to, reply_ts=reply_ts)
        return {"answer": text, "sources": [], "hits": 0}
    if wait_seconds is None:
        task["done"].wait()
    elif not task["done"].wait(wait_seconds):
        # 前端会说“这句没送进去”，那就真的别记：她算完也不补
        task["abandoned"] = True
        return {"answer": llm_pool.BUSY_REPLY, "sources": [], "hits": 0, "abandoned": True}
    result = task["result"]
    # 只有真答上话才记 answer 事件，忙线/超时不算一次交流
    answer = str((result or {}).get("answer") or "")
    if answer and answer != llm_pool.BUSY_REPLY:
        stats_rules.record("answer", "回答提问", _round_no(), note=question[:200])
    return result

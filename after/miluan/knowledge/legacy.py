from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path

from miluan.core import paths
from miluan.core import stats_rules
from miluan.knowledge import knowledge_store
from miluan.knowledge.claims import normalize_key, normalize_slot, normalize_text, normalize_value
from miluan.knowledge.wiki_page import read_frontmatter, strip_frontmatter

# 把旧运行目录里的历史样本接到认知账本：问答事实直接按养育人来源迁入，
# 旧词条页只迁能在原文里找到逐字依据的断言，找不到依据或主题对不上的只留作可读页
log = logging.getLogger("knowledge.legacy")

CONFIDENCE_MAP = {"确证": 0.9, "存疑": 0.6, "strong": 0.9, "weak": 0.6, "absurd": 0.25}
STOP_TOKENS = {
    "什么", "怎么", "为什么", "所有", "所有人", "应该", "知道", "技巧", "你的", "我们",
    "一个", "这个", "那个", "可以", "如何", "事情", "发生", "做主", "周刊", "科技",
}


def _bigrams(text: str) -> set[str]:
    clean = normalize_key(text)
    return {clean[i:i + 2] for i in range(max(0, len(clean) - 1))}


def _topic_terms(title: str) -> list[str]:
    import jieba

    terms = []
    for word in jieba.cut(str(title or "")):
        word = word.strip()
        if len(word) < 2 or word in STOP_TOKENS or word.isdigit():
            continue
        if word not in terms:
            terms.append(word)
    return terms


def _split_sentences(text: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"[\n。！？!?；;]", str(text or "")) if part.strip()]
    return [part for part in parts if len(normalize_key(part)) >= 6]


def _load_corpora(tasks_path: Path) -> list[dict]:
    sources = []
    if not tasks_path.exists():
        return sources
    try:
        tasks = json.loads(tasks_path.read_text(encoding="utf-8")).get("tasks") or []
    except (OSError, ValueError):
        return sources
    for task in tasks:
        corpus_dir = task.get("corpus_dir")
        if not corpus_dir:
            continue
        base = Path(corpus_dir)
        if not base.exists():
            continue
        text = ""
        for path in sorted(base.glob("*.txt")):
            try:
                text += path.read_text(encoding="utf-8", errors="ignore") + "\n"
            except OSError:
                continue
        if not text.strip():
            continue
        sources.append(
            {
                "task_id": task.get("id") or "",
                "title": task.get("title") or "",
                "link": task.get("link") or "",
                "text": text,
                "sentences": _split_sentences(text),
            }
        )
    return sources


def _best_quote(assertion: str, sources: list[dict]) -> tuple[str, str, str, float]:
    # 返回（来源链接, 原文句子, 任务 id, 重合度）；句子必须是语料里逐字存在的片段
    assertion_grams = _bigrams(assertion)
    if not assertion_grams:
        return "", "", "", 0.0
    best = ("", "", "", 0.0)
    for source in sources:
        for sentence in source["sentences"]:
            grams = _bigrams(sentence)
            if not grams:
                continue
            score = len(assertion_grams & grams) / len(assertion_grams)
            if score > best[3]:
                best = (source["link"], sentence, source["task_id"], score)
    return best


def _parse_page(path: Path) -> dict:
    meta = read_frontmatter(path)
    body = strip_frontmatter(path.read_text(encoding="utf-8"))
    title = ""
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("# "):
            title = line[2:].strip()
            break
    entities: list[str] = []
    assertions: list[str] = []
    section = ""
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("### "):
            section = line[4:].strip()
            continue
        if not line.startswith("- "):
            continue
        item = line[2:].strip()
        if section == "实体" and item:
            entities.append(item)
        elif section == "断言" and item:
            assertions.append(item)
    return {"meta": meta, "title": title, "entities": entities, "assertions": assertions}


def migrate_facts(memory_path: Path, base_dir: Path, state: dict) -> dict:
    summary = {"facts": 0, "skipped": 0}
    path = Path(memory_path)
    if not path.exists():
        return summary
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return summary
    existing = knowledge_store.load_cards(base_dir)
    known_sources = {
        str(evidence.get("source") or "")
        for card in existing.values()
        for claim in card["claims"].values()
        for evidence in (claim.get("evidence") or [])
    }
    for fact in data.get("facts") or []:
        if not isinstance(fact, dict):
            continue
        text = normalize_text(fact.get("text") or "")
        if not text:
            continue
        answer_id = str(fact.get("answer_id") or "").strip()
        source = knowledge_store.keeper_source(answer_id) if answer_id else f"keeper://fact/{fact.get('ts') or fact.get('round') or 'legacy'}"
        if source in known_sources:
            summary["skipped"] += 1
            continue
        topic = normalize_text(fact.get("topic") or fact.get("query") or "养育人说的事")
        query = normalize_text(fact.get("query") or topic)
        concept_id = knowledge_store.introduce(
            topic,
            aliases=[query] if query != topic else [],
            base_dir=base_dir,
            actor="migration",
        )
        confidence = CONFIDENCE_MAP.get(str(fact.get("confidence") or "").strip(), 0.75)
        evidence = [
            {
                "source": source,
                "quote": text,
                "source_type": "keeper",
                "confidence": confidence,
                "verified": True,
            }
        ]
        knowledge_store.propose_claim(
            concept_id,
            normalize_slot(query or topic),
            text,
            text,
            "fact",
            "养育人说的",
            evidence,
            confidence,
            base_dir=base_dir,
            actor="migration",
            state=state,
            bias=0.0,
        )
        known_sources.add(source)
        summary["facts"] += 1
    return summary


def migrate_wiki(wiki_dir: Path, tasks_path: Path, base_dir: Path, state: dict) -> dict:
    summary = {"pages": 0, "pages_skipped": 0, "claims": 0, "dropped": 0}
    wiki_dir = Path(wiki_dir)
    if not wiki_dir.exists():
        return summary
    sources = _load_corpora(Path(tasks_path))
    if not sources:
        return summary
    corpus_text = "\n".join(source["text"] for source in sources)
    cards = knowledge_store.load_cards(base_dir)
    known_values = {
        normalize_value(claim.get("value") or claim.get("statement"))
        for card in cards.values()
        for claim in card["claims"].values()
    }
    for page_path in sorted(wiki_dir.glob("*.md")):
        page = _parse_page(page_path)
        title = page["title"]
        if not title or not page["assertions"]:
            continue
        # 主题词至少三个字符且在语料里出现，避免“保护”这类通用词把错配页误迁进来
        topic_terms = [term for term in _topic_terms(title) if len(term) >= 3 and term in corpus_text]
        if not topic_terms:
            # 旧词条页主题与来源语料对不上（历史样本里的错配页），只留作可读页
            summary["pages_skipped"] += 1
            continue
        meta = page["meta"] or {}
        confidence = meta.get("confidence")
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = 0.85
        aliases = []
        for item in list(page["entities"]) + list(meta.get("search_keywords") or []) + topic_terms:
            item = normalize_text(item)
            if item and item not in aliases:
                aliases.append(item)
        tail = title.split("：", 1)[-1].strip() or title
        name = tail
        aliases = [alias for alias in aliases if normalize_key(alias) != normalize_key(name)]
        concept_id = knowledge_store.introduce(
            name,
            aliases=aliases,
            base_dir=base_dir,
            actor="migration",
        )
        page_claims = 0
        for index, assertion in enumerate(page["assertions"], start=1):
            statement = normalize_text(assertion)
            if not statement or normalize_value(statement) in known_values:
                summary["dropped"] += 1
                continue
            link, quote, task_id, score = _best_quote(statement, sources)
            if score < 0.45 or not quote:
                summary["dropped"] += 1
                continue
            evidence = [
                {
                    "source": link or f"legacy://task/{task_id}",
                    "quote": quote,
                    "source_type": "article",
                    "confidence": confidence,
                    "verified": True,
                }
            ]
            knowledge_store.propose_claim(
                concept_id,
                f"要点_{index}",
                statement,
                statement,
                "fact",
                "旧词条页迁移",
                evidence,
                confidence,
                base_dir=base_dir,
                actor="migration",
                state=state,
            )
            known_values.add(normalize_value(statement))
            page_claims += 1
            summary["claims"] += 1
        if page_claims:
            summary["pages"] += 1
    return summary


def migrate_runtime(
    *,
    wiki_dir=None,
    memory_path=None,
    tasks_path=None,
    base_dir=None,
    state: dict | None = None,
) -> dict:
    wiki_dir = Path(wiki_dir or paths.WIKI_DIR)
    memory_path = Path(memory_path or paths.MEMORY_PATH)
    tasks_path = Path(tasks_path or (paths.STATE_DIR / "tasks.json"))
    base_dir = Path(base_dir or paths.KNOWLEDGE_DIR)
    state = state if state is not None else stats_rules.load_state()
    return {
        "facts": migrate_facts(memory_path, base_dir, state),
        "wiki": migrate_wiki(wiki_dir, tasks_path, base_dir, state),
    }


if __name__ == "__main__":
    print(json.dumps(migrate_runtime(), ensure_ascii=False, indent=2))

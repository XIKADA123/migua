from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jieba

from miluan.llm import llm_pool
from miluan.harvest import page
from miluan.harvest.score_result import read_jsonl
from miluan.core import tasks as task_store
from miluan.knowledge import answers
from miluan.knowledge import knowledge_store
from miluan.knowledge.wiki_page import MAX_RELATED, read_frontmatter, retarget_link, write_page

from miluan.core import paths

BATCH_DIR = paths.BATCH_DIR
WIKI_DIR = paths.WIKI_DIR

SUMMARY_CHARS = 1200
MAX_ENTITIES = 8
MAX_RELATIONS = 6
MAX_ASSERTIONS = 6
MAX_KEYWORDS = 10
MAX_CONCEPTS = 6
MAX_CLAIMS_PER_CONCEPT = 6
MAX_LINKS = 6
MAX_CONSECUTIVE_FAILURES = 3
DEFAULT_WORKERS = 3
# 把筛选通过的摘要拆成命题与原文证据：命题落认知账本，同 slug 仍写一份 wiki 可读视图
_WRITE_LOCK = threading.Lock()
_TASK_LOCK = threading.Lock()

SYSTEM_PROMPT = (
    "你是麋鸹的编译器官。从原文里抽取可核对的概念与命题，不要照抄整段，也不要替原文下结论。"
    "只输出一个严格合法的 JSON 对象，字符串用英文双引号，不要尾逗号，不要输出其他文字。字段如下："
    "concepts 是最多 6 个数组，每个元素含："
    "name（概念名）、aliases（0-4 个别名或英文名）、slot（这属于该概念的哪个槽位，如 定义/参数/影响/做法）、"
    "value（用于判重的规范化取值，同槽位不同说法要给出不同 value）、statement（一句完整命题）、"
    "kind（只能是 fact/opinion/preference/plan/speculation 之一）、scope（时间或条件，没有就空字符串）、"
    "evidence（0-3 条数组，每条含 quote 与 confidence；quote 必须逐字摘自原文，不能改写，原文没有就留空数组）、"
    "confidence（0 到 1 的小数）；"
    "links（0-4 条概念关系，每条含 from、to、relation）；"
    "search_keywords（3-8 个检索词）；slug（小写英文数字连字符）；"
    "entities（2-6 个实体）；relations（1-4 条 [主语, 关系, 宾语]）；"
    "assertions（2-5 条有信息量的完整短句）；confidence（0 到 1 的小数）；related（0-3 个可能相关的 slug）。"
)

log = logging.getLogger("compile")


def load_kept() -> list[dict]:
    kept = []
    seen = set()
    for path in sorted(BATCH_DIR.glob("scored_*.jsonl")):
        for row in read_jsonl(path):
            if not row.get("kept"):
                continue
            link = str(row.get("link") or "").strip()
            if not link or link in seen:
                continue
            seen.add(link)
            kept.append(row)
    return kept


def compiled_links() -> set[str]:
    links = set()
    for path in WIKI_DIR.glob("*.md"):
        raw = read_frontmatter(path).get("source_links") or []
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            continue
        for link in raw:
            text = str(link).strip()
            if text:
                links.add(text)
    return links


def pending_count() -> int:
    # 喂给元决策的 uncompiled_entries，别让它看不见积压
    done = compiled_links()
    return sum(1 for item in load_kept() if str(item.get("link") or "") not in done)


def clean_list(value, limit: int) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def clean_relations(value) -> list[list[str]]:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if isinstance(item, (list, tuple)) and len(item) == 3:
            triple = [str(part).strip() for part in item]
            if all(triple):
                out.append(triple)
        if len(out) >= MAX_RELATIONS:
            break
    return out


def clean_slug(raw, title: str) -> str:
    text = str(raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff-]+", "-", text).strip("-")
    if not text:
        tokens = [word for word in jieba.cut(title) if len(word.strip()) >= 2]
        text = "-".join(tokens[:4]).strip("-")
    return (text or "untitled")[:60]


def fallback_keywords(title: str) -> list[str]:
    words = []
    for word in jieba.cut(title):
        word = word.strip()
        if len(word) >= 2 and word not in words:
            words.append(word)
        if len(words) >= 6:
            break
    return words


def clean_confidence(value) -> float:
    try:
        return max(0.0, min(1.0, round(float(value), 2)))
    except (TypeError, ValueError):
        return 0.3


def _load_json_tolerant(raw: str):
    """模型偶尔吐不合法 JSON（如数组里两个字符串之间漏逗号）；先原样解析，再修常见笔误。"""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    fixed = re.sub(r",\s*([\]}])", r"\1", raw)
    fixed = re.sub(r'(?<!\\)"\s+(?=")', '", ', fixed)
    try:
        return json.loads(fixed)
    except json.JSONDecodeError:
        return None


def clean_claims(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("concept") or "").strip()
        if not name:
            continue
        statement = str(item.get("statement") or item.get("value") or "").strip()
        if not statement:
            continue
        raw_evidence = item.get("evidence")
        if isinstance(raw_evidence, (str, dict)):
            raw_evidence = [raw_evidence]
        evidence = []
        for row in raw_evidence or []:
            if isinstance(row, str):
                row = {"quote": row}
            if not isinstance(row, dict):
                continue
            quote = str(row.get("quote") or row.get("text") or "").strip()
            if not quote:
                continue
            evidence.append(
                {
                    "quote": quote,
                    "confidence": clean_confidence(row.get("confidence", item.get("confidence"))),
                }
            )
            if len(evidence) >= 3:
                break
        aliases = clean_list(item.get("aliases"), 4)
        if item.get("concept") and item.get("concept") != name and item.get("concept") not in aliases:
            aliases.append(str(item.get("concept")))
        out.append(
            {
                "name": name,
                "aliases": aliases,
                "slot": str(item.get("slot") or "").strip(),
                "value": str(item.get("value") or statement).strip(),
                "statement": statement,
                "kind": str(item.get("kind") or "fact").strip().lower(),
                "scope": item.get("scope") if isinstance(item.get("scope"), (str, dict, list)) else str(item.get("scope") or ""),
                "evidence": evidence,
                "confidence": clean_confidence(item.get("confidence", 0.6)),
            }
        )
        if len(out) >= MAX_CONCEPTS * MAX_CLAIMS_PER_CONCEPT:
            break
    return out


def clean_links(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if not isinstance(item, dict):
            continue
        left = str(item.get("from") or item.get("source") or "").strip()
        right = str(item.get("to") or item.get("target") or "").strip()
        if not left or not right or left == right:
            continue
        out.append({"from": left, "to": right, "relation": str(item.get("relation") or "").strip()})
        if len(out) >= MAX_LINKS:
            break
    return out


def parse_payload(text: str, entry: dict) -> dict | None:
    cleaned = re.sub(r"```(?:json)?", "", text or "").replace("```", "").strip()
    data = _load_json_tolerant(cleaned)
    if data is None:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if match:
            data = _load_json_tolerant(match.group(0))
    if not isinstance(data, dict):
        return None

    title = str(entry.get("title") or "")
    keywords = clean_list(data.get("search_keywords"), MAX_KEYWORDS) or fallback_keywords(title)
    concepts = clean_claims(data.get("concepts"))
    assertions = clean_list(data.get("assertions"), MAX_ASSERTIONS)
    if not assertions and concepts:
        assertions = [item["statement"] for item in concepts[:MAX_ASSERTIONS]]
    entities = clean_list(data.get("entities"), MAX_ENTITIES)
    if not assertions or not keywords:
        return None
    return {
        "slug": clean_slug(data.get("slug"), title),
        "entities": entities,
        "relations": clean_relations(data.get("relations")),
        "assertions": assertions,
        "search_keywords": keywords,
        "confidence": clean_confidence(data.get("confidence")),
        "related": clean_list(data.get("related"), MAX_RELATED),
        "concepts": concepts,
        "links": clean_links(data.get("links")),
    }


def call_compile(entry: dict, summary_chars: int = SUMMARY_CHARS) -> dict | None:
    user = "\n".join(
        [
            f"标题：{entry.get('title', '')}",
            f"来源：{entry.get('source', '')}",
            f"摘要：{str(entry.get('summary', ''))[:summary_chars]}",
            f"链接：{entry.get('link', '')}",
        ]
    )
    text = llm_pool.chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        temperature=0.2,
    )
    if not text or text.strip() == llm_pool.BUSY_REPLY:
        log.warning("编译调用没拿到内容：%s", entry.get("title"))
        return None
    payload = parse_payload(text, entry)
    if payload is None:
        log.warning("编译结果解析失败：%s", entry.get("title"))
    return payload


def _workers(diet: dict) -> int:
    try:
        value = int((diet.get("compile") or {}).get("max_workers", DEFAULT_WORKERS))
    except (TypeError, ValueError):
        value = DEFAULT_WORKERS
    return max(1, value)


def _run_batch(items: list, worker, workers: int) -> list:
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(items)))) as pool:
        return list(pool.map(worker, items))


def _current_round() -> int:
    try:
        from miluan.core import progress_store

        snapshot = progress_store.peek_progress() or {}
        return max(0, int(snapshot.get("round") or 0))
    except Exception:
        return 0


def _ingest(entry: dict, payload: dict, *, source_type: str = "article") -> dict:
    summary = str(entry.get("summary") or "")
    try:
        return knowledge_store.ingest_payload(
            payload,
            entry,
            summary,
            source_type=source_type,
            base_dir=knowledge_store.knowledge_dir_for(WIKI_DIR),
            round_no=_current_round(),
            actor="compile" if source_type != "keeper" else "keeper",
        )
    except Exception:
        log.warning("命题入账失败，wiki 视图已写：%s", entry.get("title"), exc_info=True)
        return {}


def _compile_entry(entry: dict, summary_chars: int = SUMMARY_CHARS) -> dict | None:
    try:
        payload = call_compile(entry, summary_chars=summary_chars)
    except Exception:
        log.exception("编译失败：%s", entry.get("title"))
        return None
    if payload is None:
        return None
    with _WRITE_LOCK:
        write_page(entry, payload, WIKI_DIR)
    _ingest(entry, payload)
    return payload


def _compile_task(task: dict) -> bool:
    try:
        text = page.read_all(task)
        if not text.strip():
            with _TASK_LOCK:
                task_store.update(task["id"], stage=task_store.STAGE_FAILED, error="正文丢失")
            return False
        entry = {
            "title": task.get("title") or "",
            "source": task.get("source") or "主动探索",
            "summary": text,
            "link": task.get("link") or "",
        }
        payload = call_compile(entry, summary_chars=6000)
        if payload is None:
            return False
        with _WRITE_LOCK:
            write_page(entry, payload, WIKI_DIR)
        _ingest(entry, payload)
        with _TASK_LOCK:
            task_store.update(
                task["id"],
                stage=task_store.STAGE_DONE,
                paused_reason=None,
                next_intent=None,
                error=None,
            )
        return True
    except Exception:
        log.exception("任务编译失败：%s", task.get("id"))
        return False


def run_task_compile(diet: dict, dry_run: bool = False, limit: int | None = None) -> dict:
    ready = task_store.ready_tasks()
    done_links = compiled_links()
    todo = []
    skipped = 0
    for task in ready:
        link = str(task.get("link") or "").strip()
        if link and link in done_links:
            # 同链接已经成页：直接把任务收口，重试或补跑不再追加重复内容
            if not dry_run:
                task_store.update(
                    task["id"],
                    stage=task_store.STAGE_DONE,
                    paused_reason=None,
                    next_intent=None,
                    error=None,
                )
            skipped += 1
            continue
        todo.append(task)
    cap = max(0, int(limit if limit is not None else diet.get("compile", {}).get("max_tasks_per_run", 3)))
    summary = {"ready": len(ready), "compiled": 0, "failed": 0, "skipped": skipped}
    if dry_run:
        summary["would_compile"] = min(len(todo), cap)
        return summary

    workers = _workers(diet)
    todo = todo[:cap]
    failures = 0
    for start in range(0, len(todo), workers):
        chunk = todo[start:start + workers]
        results = _run_batch(chunk, _compile_task, workers)
        done = sum(1 for ok in results if ok)
        summary["compiled"] += done
        summary["failed"] += len(results) - done
        failures = failures + len(results) if done == 0 else 0
        if failures >= MAX_CONSECUTIVE_FAILURES:
            log.warning("连续 %d 条任务编译失败，本轮先停", failures)
            break
    return summary


# 养育人说的：太长没进旧简的那些，攒在这等编成知识页；链接里带 answer_id，前端据此反查改口
ANSWER_LINK_PREFIX = "keeper://answer/"


def answer_link(answer_id: str) -> str:
    return f"{ANSWER_LINK_PREFIX}{str(answer_id or '').strip()}"


def answer_id_of(link: str) -> str:
    text = str(link or "").strip()
    return text[len(ANSWER_LINK_PREFIX):] if text.startswith(ANSWER_LINK_PREFIX) else ""


def _answer_entry(row: dict) -> dict:
    topic = str(row.get("topic") or "").strip()
    query = str(row.get("query") or "").strip()
    return {
        "title": f"据养育人说 · {topic or query[:20] or '他讲的事'}",
        "source": str(row.get("source") or "据养育人说"),
        "summary": str(row.get("text") or ""),
        "link": answer_link(row.get("answer_id") or ""),
    }


def run_answer_compile(diet: dict, dry_run: bool = False, limit: int = 1) -> dict:
    """把待编的长回答编成知识页，编成一条就从待编里拿掉，别越堆越多。"""
    cap = max(0, int(limit if limit is not None else 1))
    rows = answers.backlog_entries(cap)
    summary = {"backlog": len(answers.backlog_entries(0)), "compiled": 0, "failed": 0, "skipped": 0}
    if not rows:
        return summary
    if dry_run:
        summary["would_compile"] = min(len(rows), cap)
        return summary
    done_links = compiled_links()
    for row in rows:
        entry = _answer_entry(row)
        if not answer_id_of(entry["link"]):
            continue
        if entry["link"] in done_links:
            # 上次已落页但没来得及从待编移除：补删待编，不再重复编一遍
            answers.drop_backlog([row.get("answer_id")])
            summary["skipped"] += 1
            continue
        try:
            payload = call_compile(entry)
        except Exception:
            log.exception("待编回答编译失败：%s", entry["title"])
            payload = None
        if payload is None:
            summary["failed"] += 1
            continue
        with _WRITE_LOCK:
            write_page(entry, payload, WIKI_DIR)
        _ingest(entry, payload, source_type="keeper")
        answers.drop_backlog([row.get("answer_id")])
        summary["compiled"] += 1
    return summary


def retarget_answers(old_answer_id: str, new_answer_id: str) -> int:
    """改口被接受后，页里挂的来源换成新条，改口按钮不会指回废条。"""
    return retarget_link(
        answer_link(old_answer_id),
        answer_link(new_answer_id),
        WIKI_DIR,
    )


def run_compile(diet: dict, dry_run: bool = False, limit: int | None = None) -> dict:
    kept = load_kept()
    done = compiled_links()
    todo = [entry for entry in kept if str(entry.get("link") or "").strip() not in done]
    already = len(kept) - len(todo)
    # 可行集说这轮只能编几页就只编几页，不把积压一次爆完
    if limit is not None:
        todo = todo[: max(0, int(limit))]
    summary = {
        "kept": len(kept),
        "already": already,
        "compiled": 0,
        "failed": 0,
    }
    if dry_run:
        summary["would_compile"] = len(todo)
        return summary

    workers = _workers(diet)
    failures = 0
    for start in range(0, len(todo), workers):
        chunk = todo[start:start + workers]
        results = _run_batch(chunk, _compile_entry, workers)
        done = sum(1 for payload in results if payload)
        summary["compiled"] += done
        summary["failed"] += len(results) - done
        # 熔断：一批全失败就当作连续失败，别把后面的额度也烧光
        failures = failures + len(results) if done == 0 else 0
        if failures >= MAX_CONSECUTIVE_FAILURES:
            log.warning("连续 %d 条编译失败，本轮先停", failures)
            break

    return summary

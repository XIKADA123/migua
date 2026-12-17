from __future__ import annotations

import html
import json
import logging
import re
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import datetime

import feedparser

from miluan.core import paths
from miluan.harvest.score_result import read_jsonl

BATCH_DIR = paths.BATCH_DIR
MAX_BODY_BYTES = 2 * 1024 * 1024
SUMMARY_LIMIT = 1200
USER_AGENT = "MiluanBot/0.1 (+graduation project)"
HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"
# 维基按语言分流：原只有 zh 一个地址，中文 query 打到英文站基本空手
WIKI_SEARCH_URLS = {
    "zh": "https://zh.wikipedia.org/w/api.php",
    "en": "https://en.wikipedia.org/w/api.php",
}
SO_SEARCH_URL = "https://www.so.com/s"
DEFAULT_RESULTS_PER_QUERY = 4
SEARCH_TIMEOUT_SECONDS = 8

DEPTH_FIELDS = {
    "shallow": "shallow_max_items",
    "medium": "medium_max_items",
    "deep": "deep_max_items",
}

log = logging.getLogger("forage")
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _has_cjk(text: str) -> bool:
    """带汉字的 query 走中文检索口，别丢给只认英文的 HN。"""
    return bool(_CJK_RE.search(text or ""))


def limit_for(diet: dict, depth: str) -> int:
    field = DEPTH_FIELDS.get(depth)
    if not field:
        raise ValueError(f"未知觅食深度：{depth}")
    return int(diet["forage"][field])


def read_sources(diet: dict) -> list[dict]:
    raw = diet["forage"].get("sources") or []
    sources = []
    for item in raw:
        if not isinstance(item, dict):
            log.warning("抓取源不是键值结构，跳过：%r", item)
            continue
        url = str(item.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            log.warning("抓取源地址不合法，跳过：%r", url)
            continue
        name = str(item.get("name") or url).strip()
        sources.append({"name": name, "url": url})
    return sources


def clean_text(raw: str) -> str:
    text = html.unescape(_TAG_RE.sub(" ", raw or ""))
    return _SPACE_RE.sub(" ", text).strip()[:SUMMARY_LIMIT]


def _fetch_body(url: str, timeout: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    # 自己控制超时：feedparser 直接吃 URL 时没有超时参数，单线程会一直挂着
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(MAX_BODY_BYTES)


def _entries_of(source: dict, timeout: int, fetched_at: str) -> list[dict]:
    try:
        body = _fetch_body(source["url"], timeout)
    except Exception as exc:
        log.warning("抓取 %s 失败：%s", source["name"], exc)
        return []

    parsed = feedparser.parse(body)
    if parsed.bozo:
        log.warning("抓取 %s 内容不规整：%s", source["name"], parsed.get("bozo_exception"))
    if not parsed.entries:
        log.warning("抓取 %s 没有条目，跳过", source["name"])
        return []
    log.info("抓取 %s：得到 %d 条", source["name"], len(parsed.entries))

    entries = []
    for entry in parsed.entries:
        link = str(entry.get("link") or "").strip()
        title = clean_text(str(entry.get("title") or ""))
        if not link or not title:
            continue
        entries.append(
            {
                "title": title,
                "link": link,
                "summary": clean_text(str(entry.get("summary") or "")),
                "source": source["name"],
                "found_by": "diet",
                "published": str(entry.get("published") or ""),
                "fetched_ts": fetched_at,
            }
        )
    return entries


def _attachment(interest: dict, title: str, link: str, summary: str, published: str, fetched_at: str) -> dict:
    return {
        "title": title,
        "link": link,
        "summary": summary,
        "source": "主动探索",
        "found_by": "curiosity",
        "query": str((interest or {}).get("query") or ""),
        "why": str((interest or {}).get("why") or ""),
        "published": published,
        "fetched_ts": fetched_at,
    }


def _hn_entries(interest: dict, timeout: int, fetched_at: str, limit: int) -> list[dict]:
    query = str(interest.get("query") or "").strip()
    params = urllib.parse.urlencode({"query": query, "tags": "story", "hitsPerPage": limit})
    try:
        body = _fetch_body(f"{HN_SEARCH_URL}?{params}", timeout)
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:
        log.warning("主动搜索 Hacker News「%s」失败：%s", query, exc)
        return []
    entries = []
    for hit in (data.get("hits") or [])[:limit]:
        if not isinstance(hit, dict):
            continue
        title = clean_text(str(hit.get("title") or ""))
        link = str(hit.get("url") or "").strip()
        if not link and hit.get("objectID"):
            link = f"https://news.ycombinator.com/item?id={hit['objectID']}"
        if title and link:
            entries.append(
                _attachment(interest, title, link, clean_text(str(hit.get("story_text") or "")), str(hit.get("created_at") or ""), fetched_at)
            )
    return entries


def _wiki_entries(interest: dict, timeout: int, fetched_at: str, limit: int, lang: str = "zh") -> list[dict]:
    query = str(interest.get("query") or "").strip()
    url = WIKI_SEARCH_URLS.get(lang) or WIKI_SEARCH_URLS["zh"]
    params = urllib.parse.urlencode(
        {"action": "query", "format": "json", "list": "search", "srsearch": query, "srlimit": limit}
    )
    try:
        body = _fetch_body(f"{url}?{params}", timeout)
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:
        log.warning("主动搜索维基「%s」失败：%s", query, exc)
        return []
    entries = []
    for hit in ((data.get("query") or {}).get("search") or [])[:limit]:
        if not isinstance(hit, dict):
            continue
        title = clean_text(str(hit.get("title") or ""))
        pageid = hit.get("pageid")
        link = f"https://zh.wikipedia.org/?curid={pageid}" if pageid else ""
        if title and link:
            entries.append(_attachment(interest, title, link, clean_text(str(hit.get("snippet") or "")), "", fetched_at))
    return entries


_SO_HEAD_RE = re.compile(r'<h3[^>]*class="res-title"[^>]*>([\s\S]*?)</h3>')
_SO_SUMMARY_RE = re.compile(r'<span[^>]*class="[^"]*res-list-summary[^"]*"[^>]*>([\s\S]*?)</span>')


def _so_entries(interest: dict, timeout: int, fetched_at: str, limit: int) -> list[dict]:
    query = str(interest.get("query") or "").strip()
    params = urllib.parse.urlencode({"q": query})
    try:
        body = _fetch_body(f"{SO_SEARCH_URL}?{params}", timeout)
        page_text = body.decode("utf-8", "replace")
    except Exception as exc:
        log.warning("主动搜索 360「%s」失败：%s", query, exc)
        return []
    heads = list(_SO_HEAD_RE.finditer(page_text))
    entries = []
    seen = set()
    for index, head in enumerate(heads):
        if len(entries) >= limit:
            break
        block = head.group(1)
        anchor = re.search(r'<a[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>', block)
        real = re.search(r'data-mdurl="([^"]+)"', block)
        # 没有 data-mdurl 的是 360 自己的跳转壳，不登记
        if not anchor or not real:
            continue
        link = html.unescape(real.group(1)).strip()
        if not link.startswith(("http://", "https://")) or link in seen:
            continue
        title = clean_text(html.unescape(anchor.group(2)))
        if not title:
            continue
        end = heads[index + 1].start() if index + 1 < len(heads) else min(len(page_text), head.end() + 4000)
        desc = _SO_SUMMARY_RE.search(page_text[head.end():end])
        summary = clean_text(html.unescape(desc.group(1))) if desc else ""
        seen.add(link)
        entries.append(_attachment(interest, title, link, summary, "", fetched_at))
    return entries


# 中文 → 360 → zh 维基；英文 → HN → 360 → en 维基，前一个口空手才轮到下一个
def _search_entries(interest: dict, timeout: int, fetched_at: str, limit: int) -> list[dict]:
    query = str((interest or {}).get("query") or "").strip()
    if not query:
        return []
    if _has_cjk(query):
        entries = _so_entries(interest, timeout, fetched_at, limit)
        if not entries:
            entries = _wiki_entries(interest, timeout, fetched_at, limit, lang="zh")
    else:
        entries = _hn_entries(interest, timeout, fetched_at, limit)
        if not entries:
            entries = _so_entries(interest, timeout, fetched_at, limit)
        if not entries:
            entries = _wiki_entries(interest, timeout, fetched_at, limit, lang="en")
    log.info("主动搜索「%s」：得到 %d 条", query, len(entries))
    return entries[:limit]


def known_links() -> set[str]:
    # RSS 首页半小时不换一整屏，不去重就会把旧条目当新候选
    links = set()
    for path in sorted(BATCH_DIR.glob("raw_*.jsonl")):
        for row in read_jsonl(path):
            link = str(row.get("link") or "").strip()
            if link:
                links.add(link)
    return links


def iter_entries(
    diet: dict,
    depth: str,
    interests: list[dict] | None = None,
    skip_links: set[str] | None = None,
) -> Iterator[dict]:
    limit = limit_for(diet, depth)
    timeout = int(diet["forage"]["request_timeout_seconds"])
    sources = read_sources(diet)
    if not sources and not interests:
        log.warning("diet.yaml 没有可用抓取源")
        return

    fetched_at = datetime.now().astimezone().isoformat(timespec="seconds")
    buckets = [_entries_of(source, timeout, fetched_at) for source in sources]

    cfg = diet.get("curiosity") if isinstance(diet.get("curiosity"), dict) else {}
    per_query = int(cfg.get("results_per_query", DEFAULT_RESULTS_PER_QUERY))
    search_timeout = min(timeout, SEARCH_TIMEOUT_SECONDS)
    for interest in (interests or [])[:6]:
        bucket = _search_entries(interest, search_timeout, fetched_at, max(1, per_query))
        if bucket:
            buckets.append(bucket)

    # 每个源轮着取一条，免得排在前面的 feed 把浅层配额占满
    skip = skip_links or set()
    cursor = [0] * len(buckets)
    got = 0
    dropped = 0
    while got < limit:
        picked = False
        for position, bucket in enumerate(buckets):
            if got >= limit:
                break
            while cursor[position] < len(bucket):
                item = bucket[cursor[position]]
                cursor[position] += 1
                picked = True
                if str(item.get("link") or "").strip() in skip:
                    dropped += 1
                    continue
                yield item
                got += 1
                break
        if not picked:
            break

    log.info("本轮抓取 %d 条，深度 %s，上限 %d，跳过旧条目 %d 条", got, depth, limit, dropped)

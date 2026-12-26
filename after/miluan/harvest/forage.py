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
from miluan.core import specialty
from miluan.harvest import channels
from miluan.harvest.score_result import read_jsonl

BATCH_DIR = paths.BATCH_DIR
MAX_BODY_BYTES = 2 * 1024 * 1024
SUMMARY_LIMIT = 1200
USER_AGENT = "MiluanBot/0.1 (+graduation project)"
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


def read_sources() -> list[dict]:
    """抓取源只从本地渠道文件来，仓库里不放具体源。"""
    return channels.sources()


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
    url = channels.search("hn")
    if not url:
        log.info("没配 Hacker News 检索口，这一口跳过")
        return []
    query = str(interest.get("query") or "").strip()
    params = urllib.parse.urlencode({"query": query, "tags": "story", "hitsPerPage": limit})
    try:
        body = _fetch_body(f"{url}?{params}", timeout)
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
            # 条目地址用本地模板拼，代码里不写站名；没配模板就跳过这条
            template = channels.link("hn_item")
            link = template.replace("{id}", str(hit["objectID"])) if template else ""
        if title and link:
            entries.append(
                _attachment(interest, title, link, clean_text(str(hit.get("story_text") or "")), str(hit.get("created_at") or ""), fetched_at)
            )
    return entries


def _wiki_entries(interest: dict, timeout: int, fetched_at: str, limit: int, lang: str = "zh") -> list[dict]:
    url = channels.search(f"wiki_{lang}") or channels.search("wiki_zh")
    if not url:
        log.info("没配维基检索口，这一口跳过")
        return []
    query = str(interest.get("query") or "").strip()
    params = urllib.parse.urlencode(
        {"action": "query", "format": "json", "list": "search", "srsearch": query, "srlimit": limit}
    )
    try:
        body = _fetch_body(f"{url}?{params}", timeout)
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:
        log.warning("主动搜索维基「%s」失败：%s", query, exc)
        return []
    hits = [hit for hit in ((data.get("query") or {}).get("search") or [])[:limit] if isinstance(hit, dict)]
    # 条目地址问检索口自己的接口要，代码里不写站名；要不着的这条就跳过
    links = _wiki_links(url, hits, timeout)
    entries = []
    for hit in hits:
        title = clean_text(str(hit.get("title") or ""))
        link = links.get(str(hit.get("pageid") or ""), "")
        if title and link:
            entries.append(_attachment(interest, title, link, clean_text(str(hit.get("snippet") or "")), "", fetched_at))
    return entries


def _wiki_links(url: str, hits: list[dict], timeout: int) -> dict:
    ids = [str(hit.get("pageid")) for hit in hits if hit.get("pageid")]
    if not ids:
        return {}
    params = urllib.parse.urlencode(
        {"action": "query", "format": "json", "prop": "info", "inprop": "url", "pageids": "|".join(ids)}
    )
    try:
        body = _fetch_body(f"{url}?{params}", timeout)
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:
        log.warning("取条目地址失败：%s", exc)
        return {}
    pages = (data.get("query") or {}).get("pages") or {}
    out = {}
    for page in pages.values() if isinstance(pages, dict) else []:
        if not isinstance(page, dict) or page.get("pageid") is None:
            continue
        full = str(page.get("fullurl") or "").strip()
        if full.startswith(("http://", "https://")):
            out[str(page["pageid"])] = full
    return out


_SO_HEAD_RE = re.compile(r'<h3[^>]*class="res-title"[^>]*>([\s\S]*?)</h3>')
_SO_SUMMARY_RE = re.compile(r'<span[^>]*class="[^"]*res-list-summary[^"]*"[^>]*>([\s\S]*?)</span>')


def _so_entries(interest: dict, timeout: int, fetched_at: str, limit: int) -> list[dict]:
    url = channels.search("so")
    if not url:
        log.info("没配网页检索口，这一口跳过")
        return []
    query = str(interest.get("query") or "").strip()
    params = urllib.parse.urlencode({"q": query})
    try:
        body = _fetch_body(f"{url}?{params}", timeout)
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
    sources = read_sources()
    if not sources and not interests:
        log.warning("channels.local.yaml 没有可用的抓取源")
        return

    fetched_at = datetime.now().astimezone().isoformat(timespec="seconds")
    buckets = [_entries_of(source, timeout, fetched_at) for source in sources]

    cfg = diet.get("curiosity") if isinstance(diet.get("curiosity"), dict) else {}
    per_query = int(cfg.get("results_per_query", DEFAULT_RESULTS_PER_QUERY))
    search_timeout = min(timeout, SEARCH_TIMEOUT_SECONDS)
    search_buckets = []
    for interest in (interests or [])[:6]:
        bucket = _search_entries(interest, search_timeout, fetched_at, max(1, per_query))
        if bucket:
            search_buckets.append(bucket)

    if specialty.active():
        # 定相：先取主动探索搜来的专向条目，常备源只留沾代码 / AI / 计算机的；
        # 旧 wiki 与旧任务不动，这里只筛本轮新抓的候选
        def _text(item: dict) -> str:
            return " ".join(str(item.get(key) or "") for key in ("title", "summary", "query", "why"))

        buckets = [
            [item for item in bucket if specialty.matches(_text(item))]
            for bucket in search_buckets
        ] + [
            [item for item in bucket if specialty.matches(_text(item))]
            for bucket in buckets
        ]
    else:
        buckets.extend(search_buckets)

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

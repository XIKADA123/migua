from __future__ import annotations

import html
import json
import logging
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths
from miluan.core import stats_rules
from miluan.core import tasks as task_store
from miluan.core.progress_store import now_iso
from miluan.harvest import page
from miluan.knowledge import chat_memory
from miluan.knowledge.voice import PERSONA
from miluan.llm import llm_pool

# 投喂篮是养育人单独放东西的地方：自己的账本、自己的锁，不占觅食待读的 MAX_PENDING
FEEDS_PATH = paths.FEEDS_PATH
FEEDS_LOCK = paths.lock_path("feeds")
LOCK_WAIT_SECONDS = 10

MAX_PENDING = 5
MAX_URL_CHARS = 500
MAX_NOTE_CHARS = 80
MAX_TITLE_CHARS = 60
MAX_COMMENT_CHARS = 30
MAX_TRAIL_CHARS = 60
MAX_READ = 200

STATUS_PENDING = "pending"
STATUS_TAKEN = "taken"
STATUS_DONE = "done"
STATUS_REFUSED = "refused"
STATUS_BAD = "bad"

# 挑食线：不饿又不好奇就不动；审慎高的先搁一轮；固执高的碰上没推荐语的干脆不碰
TASTE_SATIETY = 50
TASTE_CURIOSITY = 65
CAUTION_HOLD = 70
STUBBORN_REFUSE = 80

_TITLE_RE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
_TAG_RE = re.compile(r"(?s)<[^>]+>")
_SPACE_RE = re.compile(r"\s+")

log = logging.getLogger("feeds")

COMMENT_PROMPT = (
    PERSONA
    + "\n养育人往你篮子里放了这篇，你刚读完。"
    "说一句真话：合不合口，具体好在哪、哪读不下去。"
    "不超过三十个字，一两句，别夸，别客套，别复述标题，别写“这篇文章”。"
    "只输出 JSON，示例只给格式，内容要换成你自己的："
    '{"comment": "前半清楚，后面全是公式", "like": false}。'
    "别把示例或字段说明抄进去。"
)


def _empty() -> dict:
    return {"version": 1, "feeds": []}


def _new_id() -> str:
    return f"f_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}_{uuid.uuid4().hex[:6]}"


def _read() -> dict:
    if not FEEDS_PATH.exists():
        return _empty()
    try:
        data = json.loads(FEEDS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("feeds.json 解析失败，按空篮子处理")
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("feeds"), list):
        log.warning("feeds.json 结构不对，按空篮子处理")
        return _empty()
    return data


def _write(data: dict) -> None:
    FEEDS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(FEEDS_PATH.parent), prefix=".feeds-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, FEEDS_PATH)
    finally:
        if Path(tmp_path).exists():
            Path(tmp_path).unlink()


@contextmanager
def _locked():
    lock = FileLock(str(FEEDS_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def load() -> list[dict]:
    with _locked():
        return list(_read().get("feeds") or [])


def list_feeds(limit: int = MAX_READ) -> list[dict]:
    rows = load()
    if int(limit) <= 0:
        return rows
    return rows[-max(1, min(MAX_READ, int(limit))):]


def pending() -> list[dict]:
    return [feed for feed in load() if feed.get("status") == STATUS_PENDING]


def get(feed_id: str) -> dict | None:
    for feed in load():
        if feed.get("id") == feed_id:
            return feed
    return None


def _find(feeds: list[dict], feed_id: str) -> dict | None:
    for feed in feeds:
        if feed.get("id") == feed_id:
            return feed
    return None


def _clip(value, size: int) -> str:
    return _SPACE_RE.sub(" ", str(value or "")).strip()[:size]


def _fetch_title(url: str, timeout: int) -> tuple[str, str | None]:
    """登记时就抓一次标题：打不开就记“坏了”，不让空壳进篮子。"""
    try:
        raw = page.fetch_html(url, timeout)
    except Exception as exc:
        return "", f"{type(exc).__name__}: {exc}"[:200]
    match = _TITLE_RE.search(raw)
    if match:
        title = html.unescape(_TAG_RE.sub(" ", match.group(1)))
    else:
        text = page.extract_text(raw)
        title = next((line for line in text.splitlines() if line.strip()), "")
    return _clip(title, MAX_TITLE_CHARS), None


def _blocked_reason(link: str) -> str:
    """同一条链接如果她篮子里有、待读里有、或者已经编成页，就不重复喂。"""
    if any(str(feed.get("url") or "") == link for feed in _read().get("feeds") or []):
        return "这个她有了"
    if any(str(task.get("link") or "") == link for task in task_store.load()):
        return "这个她有了"
    try:
        from miluan.knowledge import wiki_compile

        if link in wiki_compile.compiled_links():
            return "这个她有了"
    except Exception as exc:
        log.debug("查知识页链接失败：%s", exc)
    return ""


def add(url: str, note: str = "", timeout: int = 8) -> dict:
    link = str(url or "").strip()
    if not link:
        return {"ok": False, "error": "链接不能为空"}
    if len(link) > MAX_URL_CHARS:
        return {"ok": False, "error": "链接太长"}
    parsed = urlparse(link)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"ok": False, "error": "只收 http/https 链接"}
    clean_note = _clip(note, MAX_NOTE_CHARS)

    title, error = _fetch_title(link, max(2, int(timeout)))
    with _locked():
        data = _read()
        reason = _blocked_reason(link)
        if reason:
            return {"ok": False, "error": reason}
        if sum(1 for feed in data.get("feeds") or [] if feed.get("status") == STATUS_PENDING) >= MAX_PENDING:
            return {"ok": False, "error": f"篮子里还有 {MAX_PENDING} 份没动，等等再给"}
        record = {
            "id": _new_id(),
            "url": link,
            "title": title or link,
            "note": clean_note,
            "status": STATUS_BAD if error else STATUS_PENDING,
            "error": error,
            "task_id": None,
            "comment": None,
            "like": None,
            "held_round": 0,
            "trail": [{"ts": now_iso(), "round": 0, "action": "fed", "note": clean_note}],
            "created_ts": now_iso(),
            "updated_ts": now_iso(),
        }
        data.setdefault("feeds", []).append(record)
        _write(data)
    if error:
        log.info("投喂没打开 %s：%s", link, error)
        # 递过来的东西打不开：这是个意外，惊一下，但不进篮子也不动三围
        stats_rules.record("feed_bad", "投喂养不进去", 0, note=link)
        return {"ok": False, "error": f"打不开：{error}", "feed": record}
    log.info("收进投喂篮：%s", record["title"])
    return {"ok": True, "feed": record}


def mark(
    feed_id: str,
    status: str | None = None,
    *,
    round_no: int = 0,
    action: str = "",
    note: str = "",
    **fields,
) -> dict | None:
    with _locked():
        data = _read()
        feed = _find(data.get("feeds") or [], feed_id)
        if feed is None:
            return None
        if status:
            feed["status"] = status
        for key, value in fields.items():
            feed[key] = value
        feed["updated_ts"] = now_iso()
        feed.setdefault("trail", []).append(
            {
                "ts": now_iso(),
                "round": int(round_no or 0),
                "action": action or status or "note",
                "note": _clip(note, MAX_TRAIL_CHARS),
            }
        )
        _write(data)
        return dict(feed)


def withdraw(feed_id: str) -> dict:
    """养育人还能从篮子里拿回去：只有还没被动过的才撤得掉。"""
    chat_text = ""
    with _locked():
        data = _read()
        rows = data.get("feeds") or []
        feed = _find(rows, feed_id)
        if feed is None:
            return {"ok": False, "error": "篮子里没有这条"}
        if feed.get("status") != STATUS_PENDING:
            return {"ok": False, "error": "她已经动过了，撤不回来"}
        chat_text = f"投喂：{feed.get('title') or feed.get('url')}"
        data["feeds"] = [row for row in rows if row.get("id") != feed_id]
        _write(data)
    # 篮子拿回来了，对话流里那句“投喂：…”也要一起消失，不然像她还欠着一句没回
    if chat_text:
        chat_memory.remove("user", chat_text)
    log.info("撤回投喂：%s", feed.get("title") or feed.get("url"))
    return {"ok": True, "feed": dict(feed)}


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


MAX_COMMENT_TRIES = 3


def _comment_retry(feed: dict, round_no: int) -> None:
    """短评没说出来：留一次重试机会，连续三次还不行就收口成“读完了”，别一直卡在 taken。"""
    tries = int(feed.get("comment_tries") or 0) + 1
    if tries >= MAX_COMMENT_TRIES:
        mark(
            feed["id"],
            STATUS_DONE,
            round_no=round_no,
            action="done",
            note="读完了，短评没说出来",
            comment_tries=tries,
        )
    else:
        mark(
            feed["id"],
            None,
            round_no=round_no,
            action="retry",
            note="短评没说出来，下次再试",
            comment_tries=tries,
        )
    return None


def comment_pending(round_no: int) -> int:
    """读完后短评没落下的（模型失败 / 正文丢失）在下一轮补上；三次失败就收口，不留悬空 taken。"""
    handled = 0
    for feed in load():
        if feed.get("status") != STATUS_TAKEN:
            continue
        task = next((item for item in task_store.load() if item.get("id") == feed.get("task_id")), None)
        if task is None or task.get("stage") == task_store.STAGE_FAILED:
            mark(feed["id"], STATUS_DONE, round_no=round_no, action="done", note="这条没读成，没留下什么")
            handled += 1
            continue
        if task.get("stage") in (task_store.STAGE_READY, task_store.STAGE_DONE):
            comment_on(feed["id"], task["id"], round_no)
            handled += 1
    return handled


def comment_on(feed_id: str, task_id: str, round_no: int) -> str | None:
    """切块全部读完才评：一次小模型调用同时给短评和“合不合口”，别对没读的链接瞎说。"""
    feed = get(feed_id)
    if feed is None or feed.get("status") != STATUS_TAKEN:
        return None
    task = next((item for item in task_store.load() if item.get("id") == task_id), None)
    body = page.read_all(task, 3500) if task else ""
    if not body.strip():
        mark(feed_id, STATUS_DONE, round_no=round_no, action="done", note="读完了，没留下什么")
        return None
    lines = [f"【养育人给的】{feed.get('title') or feed.get('url')}"]
    note = str(feed.get("note") or "").strip()
    if note:
        lines.append(f"【他写的推荐语】{note}")
    lines.append("【正文摘录】\n" + body)
    try:
        raw = llm_pool.chat(
            [
                {"role": "system", "content": COMMENT_PROMPT},
                {"role": "user", "content": "\n".join(lines)},
            ],
            temperature=0.8,
        )
        data = _load_json(raw) or {}
    except Exception as exc:
        log.warning("投喂短评失败：%s", exc)
        return _comment_retry(feed, round_no)

    comment = _clip(data.get("comment"), MAX_COMMENT_CHARS)
    if not comment:
        return _comment_retry(feed, round_no)
    like = data.get("like") is True
    mark(
        feed_id,
        STATUS_DONE,
        round_no=round_no,
        action="done",
        note=comment,
        comment=comment,
        like=like,
    )
    # 短评进对话流：她记得自己说过，页面也能当一句她的话看
    chat_memory.append("assistant", comment)
    stats_rules.record(
        "feed_like" if like else "feed_dislike",
        "投喂合口" if like else "投喂不合口",
        round_no,
        note=comment,
        extra={"feed_id": feed_id, "url": feed.get("url")},
    )
    log.info("投喂短评（%s）：%s", "合口" if like else "不合口", comment)
    return comment

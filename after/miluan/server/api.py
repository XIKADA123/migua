from __future__ import annotations

import io
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from miluan.core import activity
from miluan.core import door
from miluan.core import specialty
from miluan.output import export_bundle
from miluan.llm import llm_pool
from miluan.core import config
from miluan.core import paths
from miluan.core import progress_store
from miluan.knowledge import qa
from miluan.knowledge import chat_memory
from miluan.knowledge import dismissed
from miluan.knowledge import visit
from miluan.knowledge import followup
from miluan.knowledge import feeds
from miluan.knowledge import answers
from miluan.knowledge import knowledge_store
from miluan.knowledge import questions
from miluan.knowledge import knock
from miluan.knowledge import looks
from miluan.knowledge import keeper_notes
from miluan.knowledge import long_memory
from miluan.knowledge import invite
from miluan.knowledge import topic_title
from miluan.harvest import curiosity
from miluan.harvest import queue_recover
from miluan.harvest import queue_store
from miluan.core import stats_rules
from miluan.server import nightwatch
from filelock import Timeout
from flask import Flask, jsonify, request, send_file
from miluan.knowledge.wiki_page import read_frontmatter, strip_frontmatter

WIKI_DIR = paths.WIKI_DIR
REPORTS_DIR = paths.REPORTS_DIR
LOGS_PATH = paths.LOG_PATH
DECISIONS_PATH = paths.DECISIONS_PATH
MEMORY_PATH = paths.MEMORY_PATH
MILESTONES_PATH = paths.MILESTONES_PATH

MAX_QUESTION_CHARS = 200
# 前端只通过这里取数据；读接口尽量只读文件，问答固定走 qa.ask()，不绕过队列和凭据池
MAX_CONTENT_CHARS = 200
MAX_TOPIC_CHARS = 80

app = Flask(__name__)
log = logging.getLogger("api")


def _read_json(path: Path, fallback):
    if not path.exists():
        return fallback
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        log.warning("JSON 解析失败：%s", path.name)
        return fallback
    return data


def _last_jsonl(path: Path) -> dict | None:
    if not path.exists():
        return None
    last = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            last = line
    if last is None:
        return None
    try:
        row = json.loads(last)
    except json.JSONDecodeError:
        return None
    return row if isinstance(row, dict) else None


def _progress_snapshot() -> tuple[dict | None, str | None]:
    # 执行流整轮拿着 progress.lock，状态接口不能跟着等；progress.json 原子替换写，无锁读不会读到半截
    progress = progress_store.peek_progress()
    if progress is None:
        return None, "progress.json 读取失败"
    return progress, None


def _current_round() -> int:
    snapshot, _ = _progress_snapshot()
    try:
        return int((snapshot or {}).get("round") or 0)
    except (TypeError, ValueError):
        return 0


def _wiki_pages() -> list[dict]:
    pages = []
    if not WIKI_DIR.exists():
        return pages
    for path in sorted(WIKI_DIR.glob("*.md")):
        pages.append(
            {
                "slug": path.stem,
                "meta": read_frontmatter(path),
                "body": strip_frontmatter(path.read_text(encoding="utf-8")).strip(),
            }
        )
    return pages


@app.after_request
def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
    return response


@app.errorhandler(404)
def _not_found(_error):
    return jsonify({"error": "not found"}), 404


@app.errorhandler(500)
def _server_error(error):
    log.error("接口内部错误：%s", error)
    return jsonify({"error": "internal error"}), 500


def _mood_reaction() -> dict | None:
    """最近一条带情绪增量的事件，人形据此闪一下（惊/怒/羞/哀/喜）。"""
    for event in reversed(stats_rules.read_events()[-60:]):
        deltas = event.get("deltas") or {}
        mood = {key: int(value) for key, value in deltas.items() if key in stats_rules.INITIAL_MOOD and value}
        if not mood:
            continue
        # 互斥会把被压下去的情绪记成负数；这里只认这次真正涨起来的那一样
        rising = {key: value for key, value in mood.items() if value > 0}
        pool = rising or mood
        key = max(pool, key=lambda item: abs(pool[item]))
        return {"key": key, "delta": pool[key], "ts": event.get("ts"), "kind": event.get("kind")}
    return None


@app.get("/api/status")
def api_status():
    progress, warning = _progress_snapshot()
    decision = _last_jsonl(DECISIONS_PATH) or {}
    report_files = sorted(REPORTS_DIR.glob("*.json"))
    # 三围按“到现在”的衰减显示：账本只在事件时落盘，否则间隔里数字一直冻着
    book = stats_rules.load_state()
    live = nightwatch.state_now()
    return jsonify(
        {
            "progress": progress,
            "progress_warning": warning,
            "activity": activity.current_snapshot(),
            "stats": {
                **book,
                "status": live["status"],
                "pantry": live["pantry"],
                "mood": stats_rules.mood_of(book),
                "mood_reaction": _mood_reaction(),
            },
            "wiki_pages": len(_wiki_pages()),
            "keys": llm_pool.key_status(),
            "last_decision": decision.get("decision"),
            "last_report": report_files[-1].name if report_files else None,
            "curiosity": curiosity.latest(),
            "specialty": specialty.snapshot(),
            "schedule": nightwatch.snapshot(),
        }
    )


@app.post("/api/run")
def api_run():
    body = request.get_json(silent=True) or {}
    result = nightwatch.spawn(dry_run=bool(body.get("dry_run")))
    if not result.get("started"):
        return jsonify(result), 409
    return jsonify(result), 202


@app.post("/api/door")
def api_door():
    # 门禁只管“出门”：锁上后不觅食、不应急出门，屋里读书编译照旧
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("locked"), bool):
        return jsonify({"error": "locked 必须是 true 或 false"}), 400
    note = body.get("note")
    if note is not None:
        note = str(note).strip()
        if len(note) > door.MAX_NOTE_CHARS:
            return jsonify({"error": f"附言不能超过 {door.MAX_NOTE_CHARS} 字"}), 400
    payload = door.set_locked(body["locked"], note)
    # 门被突然扣上：先是一愣，惊一下，但不改任何三围
    if body["locked"]:
        stats_rules.record("door_locked", "门被扣上", _current_round(), note=note or "")
    # 附言进对话流：她醒来第一轮读上下文就能看见，不必自己去翻门禁
    if note:
        chat_memory.append("user", f"养育人{'关门' if body['locked'] else '开门'}：{note}")
    return jsonify({"ok": True, **payload})


@app.post("/api/specialty")
def api_specialty():
    # 自设专向开关：只改之后的主动探索方向，旧知识、旧词条页与旧念头都不搬家
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("active"), bool):
        return jsonify({"error": "active 必须是 true 或 false"}), 400
    return jsonify({"ok": True, **specialty.set_active(body["active"])})


@app.post("/api/gaze")
def api_gaze():
    # 被盯着看：只记一笔害羞，不叫醒、不写对话；限频交给前端
    stats_rules.record("gaze", "被盯着看", _current_round(), note="鼠标停在身上")
    return jsonify({"ok": True})


@app.post("/api/mood")
def api_mood():
    # 调试用：直接给某个情绪加减，正式流程不调用
    body = request.get_json(silent=True) or {}
    key = str(body.get("key") or "")
    try:
        delta = int(body.get("delta") or 0)
    except (TypeError, ValueError):
        delta = 0
    if key not in stats_rules.INITIAL_MOOD or not delta:
        return jsonify({"error": "参数不对"}), 400
    stats_rules.record(
        "mood_test", "调试情绪", _current_round(), note=f"{key}{delta:+d}", mood={key: delta}
    )
    return jsonify({"ok": True, "mood": stats_rules.load_state().get("mood")})


@app.post("/api/knock")
def api_knock():
    body = request.get_json(silent=True) or {}
    # 只有她睡着时才敲得动；不跑整轮，只让她睁眼回一句
    schedule = nightwatch.snapshot()
    if schedule.get("running"):
        return jsonify({"error": "她正忙着，别敲"}), 409
    # 醒着时点人偶脑袋：不说话不叫醒，只在她被连敲三下时记一笔疲惫
    if body.get("awake"):
        return jsonify(knock.tap(_current_round()))
    if not schedule.get("sleeping"):
        return jsonify({"error": "她醒着，不用敲"}), 409
    result = knock.knock(_current_round())
    if not result.get("ok"):
        return jsonify(result), 429
    return jsonify(result)


@app.get("/api/state")
def api_state():
    return jsonify(
        {
            "state": stats_rules.load_state(),
            "milestones": _read_json(MILESTONES_PATH, {"reached": []}),
        }
    )


@app.get("/api/events")
def api_events():
    limit = request.args.get("limit", default=50, type=int)
    limit = max(1, min(500, limit))
    events = stats_rules.read_events()
    return jsonify({"total": len(events), "events": events[-limit:]})


@app.get("/api/wiki")
def api_wiki():
    pages = _wiki_pages()
    return jsonify({"total": len(pages), "pages": pages})


@app.get("/api/knowledge")
def api_knowledge():
    # 认知账本：概念卡、命题版本链与最近判决留痕；wiki 只是给人看的可读视图
    raw = request.args.get("limit", default=60, type=int)
    limit = max(1, min(500, raw))
    base_dir = knowledge_store.knowledge_dir_for(WIKI_DIR)
    concepts = knowledge_store.list_concepts(base_dir=base_dir)
    events = knowledge_store.read_events(base_dir=base_dir)
    return jsonify(
        {
            "total": len(concepts),
            "concepts": concepts,
            "events_total": len(events),
            "events": events[-limit:],
        }
    )


@app.get("/api/curiosity")
def api_curiosity():
    raw = request.args.get("limit", default=40, type=int)
    limit = 0 if raw == 0 else max(1, min(200, raw))
    records = curiosity.read_records(limit)
    # 你按过「不理」的那条就别再端上来；换设备、清缓存也一样
    hidden = dismissed.seen("initiative")
    if hidden:
        records = [row for row in records if str(row.get("ts") or "") not in hidden]
    # 一起把回答账本带出去：前端按 topic+query 对上，不必再发一次请求
    return jsonify(
        {
            "total": len(records),
            "latest": records[-1] if records else None,
            "records": records[::-1],
            "answers": answers.list_all(0),
        }
    )


@app.get("/api/chat/history")
def api_chat_history():
    raw = request.args.get("limit", default=40, type=int)
    limit = 0 if raw == 0 else max(1, min(200, raw))
    messages = chat_memory.history(limit)
    return jsonify({"total": len(messages), "messages": messages})


@app.get("/api/chat/visits")
def api_chat_visits():
    raw = request.args.get("limit", default=50, type=int)
    limit = 0 if raw == 0 else max(1, min(200, raw))
    rows = visit.read_visits(limit)
    return jsonify({"total": len(rows), "visits": rows})


@app.get("/api/chat/followups")
def api_chat_followups():
    limit = request.args.get("limit", default=20, type=int)
    limit = max(1, min(100, limit))
    rows = followup.read_followups(limit)
    hidden = dismissed.seen("followup")
    if hidden:
        rows = [row for row in rows if str(row.get("ts") or "") not in hidden]
    return jsonify({"total": len(rows), "followups": rows})


@app.post("/api/chat/dismiss")
def api_chat_dismiss():
    """收起来：她留的话（initiative）或她接的话（followup），记在服务端，不只藏在这台浏览器。"""
    body = request.get_json(silent=True) or {}
    result = dismissed.add(str(body.get("kind") or ""), str(body.get("ts") or ""))
    if not result.get("ok"):
        return jsonify({"error": result.get("error") or "没记下来"}), 400
    return jsonify(result)


@app.post("/api/chat/titles")
def api_chat_titles():
    """话题名让她自己读出来：只给还没名字的几段，起过的按原文缓存，不重复问。"""
    body = request.get_json(silent=True) or {}
    items = body.get("items") or []
    if not isinstance(items, list):
        return jsonify({"error": "items 应是列表"}), 400
    return jsonify({"titles": topic_title.resolve(items)})


@app.get("/api/chat/looks")
def api_chat_looks():
    # 停留够久才算一次回看，这里用全量聚合，前端据此判 D1/D2
    data = looks.read_looks(all_rows=True)
    return jsonify({"total": len(data["gaps"]), **data})


@app.post("/api/chat/looks")
def api_chat_look_add():
    body = request.get_json(silent=True) or {}
    key = str(body.get("key") or "").strip()
    if not key:
        return jsonify({"error": "key 不能为空"}), 400
    record = looks.append_look(key, str(body.get("turn_ts") or ""), body.get("ms") or 0)
    return jsonify({"ok": True, "look": record})


@app.get("/api/chat/notes")
def api_chat_notes():
    # 批注只有存在后端，D3 才能永久；limit=0 表示全量
    raw = request.args.get("limit", default=500, type=int)
    limit = 0 if raw == 0 else max(1, min(2000, raw))
    rows = keeper_notes.read_notes(limit)
    return jsonify({"total": len(rows), "notes": rows})


@app.post("/api/chat/notes")
def api_chat_note_save():
    body = request.get_json(silent=True) or {}
    key = str(body.get("key") or "").strip()
    if not key:
        return jsonify({"error": "key 不能为空"}), 400
    text = str(body.get("text") or "").strip()
    if len(text) > keeper_notes.MAX_TEXT_CHARS:
        return jsonify({"error": f"text 不能超过 {keeper_notes.MAX_TEXT_CHARS} 字"}), 400
    record = keeper_notes.upsert_note(key, str(body.get("turn_ts") or ""), text)
    return jsonify({"ok": True, "note": record, "notes": keeper_notes.read_notes(0)})


@app.post("/api/chat/invite")
def api_chat_invite():
    # 她正忙一轮时不插队，避免和觅食/回看抢模型凭据
    progress = progress_store.try_read_progress(timeout=1.0)
    if progress is None or progress.get("state") == progress_store.BUSY:
        return (
            jsonify(
                {
                    "accepted": False,
                    "busy": True,
                    "text": "她现在正忙，等这一轮跑完再叫她。",
                }
            ),
            202,
        )
    body = request.get_json(silent=True) or {}
    turn_ts = str(body.get("turn_ts") or "").strip()
    if not turn_ts:
        return jsonify({"error": "turn_ts 不能为空"}), 400
    try:
        result = invite.invite(turn_ts)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify(result)


@app.get("/api/feed")
def api_feed_list():
    # 投喂篮独立账本：前端用它显示篮子里还剩几份、哪几份她没动
    raw = request.args.get("limit", default=50, type=int)
    limit = 0 if raw == 0 else max(1, min(200, raw))
    rows = feeds.list_feeds(limit)
    return jsonify({"total": len(rows), "pending": len(feeds.pending()), "feeds": rows[::-1]})


@app.post("/api/feed")
def api_feed_add():
    # 她正忙也照收：食物进篮子，等她下一轮醒来自己决定碰不碰，不插队
    body = request.get_json(silent=True) or {}
    url = str(body.get("url") or "").strip()
    note = str(body.get("note") or "").strip()
    if not url:
        return jsonify({"error": "url 不能为空"}), 400
    if len(note) > feeds.MAX_NOTE_CHARS:
        return jsonify({"error": f"推荐语不能超过 {feeds.MAX_NOTE_CHARS} 字"}), 400
    try:
        timeout = int(config.load_diet()["forage"]["request_timeout_seconds"])
    except (KeyError, TypeError, ValueError):
        timeout = 8
    result = feeds.add(url, note, timeout)
    if not result.get("ok"):
        feed = result.get("feed") or {}
        # 打不开的已经落成“坏了”留档；重复和满篮直接退回，不占账本
        status = 200 if feed.get("status") == feeds.STATUS_BAD else 409
        return jsonify({"error": result.get("error"), "feed": feed or None}), status
    feed = result["feed"]
    # 在对话流留一句“养育人投喂”，她之后看到这条才知道是他放的
    chat_memory.append("user", f"投喂：{feed.get('title') or feed.get('url')}")
    return jsonify({"ok": True, "feed": feed}), 202


@app.get("/api/questions")
def api_questions():
    # 她主动问养育人的问题，带上最新一条回答（含她信没信、她的回应），对话页据此渲染入口
    raw = request.args.get("limit", default=100, type=int)
    limit = 0 if raw == 0 else max(1, min(100, raw))
    rows = questions.list_all(limit)
    all_answers = answers.list_all(0)
    out = []
    for q in rows:
        qid = q.get("id")
        linked = [a for a in all_answers if a.get("question_id") == qid]
        primary = next(
            (a for a in linked if a.get("kind") == answers.KIND_ANSWER and a.get("status") != answers.STATUS_WITHDRAWN),
            None,
        )
        revision = next((a for a in linked if a.get("kind") == answers.KIND_REVISION), None)
        out.append({**q, "kind": questions.kind_of(q), "answer": revision or primary})
    return jsonify({"total": len(out), "asking": len(questions.pending()), "questions": out[::-1]})


@app.post("/api/questions/<question_id>/dismiss")
def api_question_dismiss(question_id: str):
    # 她读完没被说服，养育人把这条收起来：as_topic 表示不按答收、只当话题聊过
    body = request.get_json(silent=True) or {}
    by = questions.DISMISSED_BY_TOPIC if body.get("as_topic") else questions.DISMISSED_BY_KEEPER
    result = questions.dismiss(question_id, by)
    if result.get("ok"):
        note = str((result.get("question") or {}).get("question") or "")[:200]
        if by == questions.DISMISSED_BY_TOPIC:
            # 不答、只当话题聊过：不算拒绝，好奇 +1
            stats_rules.record(
                "dismiss_topic", "不答，只当话题聊过", _current_round(),
                note=note, extra={"question_id": question_id, "by": by},
            )
        else:
            # 明确拒绝：人更固执，信任 −2
            stats_rules.record(
                "dismiss_keeper", "不想聊这条", _current_round(),
                note=note, trust=-2, extra={"question_id": question_id, "by": by},
            )
        return jsonify(result)
    return jsonify(result), 404 if "没有" in str(result.get("error")) else 409


@app.get("/api/answer")
def api_answer_list():
    # 回答账本：兼容旧调用，新前端走 /api/questions
    raw = request.args.get("limit", default=200, type=int)
    limit = 0 if raw == 0 else max(1, min(200, raw))
    rows = answers.list_all(limit)
    return jsonify({"total": len(rows), "pending": len(answers.pending()), "answers": rows[::-1]})


@app.post("/api/answer")
def api_answer_add():
    body = request.get_json(silent=True) or {}
    text = str(body.get("answer") or "").strip()
    if not text:
        return jsonify({"error": "回答不能为空"}), 400
    if len(text) > answers.MAX_ANSWER_CHARS:
        return jsonify({"error": f"回答不能超过 {answers.MAX_ANSWER_CHARS} 字"}), 400
    question_id = str(body.get("question_id") or "").strip()
    if question_id:
        q = questions.get(question_id)
        if not q:
            return jsonify({"error": "找不到这个问题"}), 404
        if questions.kind_of(q) != questions.KIND_ASK:
            return jsonify({"error": "这条只是她顺口说的，不用答"}), 409
        if q.get("status") != questions.STATUS_ASKING:
            return jsonify({"error": "这个问题已经答过了，要改就点更正"}), 409
        result = answers.add(
            str(q.get("topic") or ""), str(q.get("question") or ""), text,
            round_no=_current_round(), question_id=question_id,
        )
        if not result.get("ok"):
            return jsonify(result), 409
        questions.answered(question_id, result["answer"]["id"])
        # 你的回答也要进对话流，否则她“接着说”时读不到你答了什么，线就断了
        chat_memory.append("user", text)
        return jsonify(result), 202
    # 兼容旧调用：没带 question_id 时回退到直接传 topic+query
    query = str(body.get("query") or "").strip()
    if not query:
        return jsonify({"error": "question_id 不能为空"}), 400
    result = answers.add(str(body.get("topic") or ""), query, text, round_no=_current_round())
    if not result.get("ok"):
        return jsonify(result), 409
    chat_memory.append("user", text)
    return jsonify(result), 202


@app.delete("/api/answer/<answer_id>")
def api_answer_withdraw(answer_id: str):
    record = answers.get(answer_id)
    result = answers.withdraw(answer_id)
    if result.get("ok"):
        # 撤回了就把对话流里那句也擦掉，别留个她没读过的虚影
        if record and str(record.get("answer") or ""):
            chat_memory.remove("user", str(record["answer"]))
        # 撤回后那道题退回「等你答」：不然页面一直挂着“等她读”，她其实永远读不到
        qid = str((record or {}).get("question_id") or "")
        if qid:
            questions.mark(qid, questions.STATUS_ASKING, answer_id=None, answered_ts=None)
        return jsonify(result)
    return jsonify(result), 409 if "读过了" in str(result.get("error")) else 404


@app.post("/api/answer/<answer_id>/revise")
def api_answer_revise(answer_id: str):
    body = request.get_json(silent=True) or {}
    text = str(body.get("answer") or "").strip()
    if len(text) > answers.MAX_ANSWER_CHARS:
        return jsonify({"error": f"新说法不能超过 {answers.MAX_ANSWER_CHARS} 字"}), 400
    result = answers.revise(answer_id, text, round_no=_current_round())
    if not result.get("ok"):
        return jsonify(result), 409
    chat_memory.append("user", text)
    return jsonify(result), 202


@app.delete("/api/feed/<feed_id>")
def api_feed_remove(feed_id: str):
    # 篮子抽屉里的“撤回”：只有她还没动过的那份拿得回来
    result = feeds.withdraw(feed_id)
    if result.get("ok"):
        return jsonify(result)
    return jsonify(result), 409 if "动过" in str(result.get("error")) else 404


@app.get("/api/memory")
def api_memory():
    long_term = long_memory.view()
    limit = request.args.get("limit", default=8, type=int)
    limit = max(1, min(50, limit))
    short_term = activity.recent(limit)
    return jsonify(
        {
            "available": long_term is not None,
            "data": long_term or {},
            "long_term": {"available": long_term is not None, "data": long_term or {}},
            "short_term": short_term,
            "current": activity.current_snapshot(),
            "wiki_pages": len(_wiki_pages()),
        }
    )


@app.get("/api/activity")
def api_activity():
    limit = request.args.get("limit", default=8, type=int)
    limit = max(1, min(50, limit))
    payload = activity.recent(limit)
    payload["current"] = activity.current_snapshot()
    payload["wiki_pages"] = len(_wiki_pages())
    return jsonify(payload)


_REPORT_SUM_KEYS = (
    "rounds",
    "partial_rounds",
    "foraged_entries",
    "batch_kept",
    "compiled_pages",
    "events",
)


def _cumulative_report(date: str, files: list[Path]) -> dict:
    totals = {key: 0 for key in _REPORT_SUM_KEYS}
    totals["wiki_pages"] = 0
    latest = None
    for path in files:
        if date and path.stem > date:
            continue
        payload = _read_json(path, {})
        if not isinstance(payload, dict):
            continue
        row = payload.get("totals") or {}
        for key in _REPORT_SUM_KEYS:
            try:
                totals[key] += max(0, int(row.get(key) or 0))
            except (TypeError, ValueError):
                continue
        latest = payload
    if latest:
        try:
            totals["wiki_pages"] = max(0, int((latest.get("totals") or {}).get("wiki_pages") or 0))
        except (TypeError, ValueError):
            totals["wiki_pages"] = 0
    return {
        "date": date or str((latest or {}).get("date") or datetime.now().strftime("%Y-%m-%d")),
        "generated_ts": str((latest or {}).get("generated_ts") or ""),
        "rounds": [],
        "totals": totals,
        "cumulative": True,
    }


@app.get("/api/report")
def api_report():
    date = request.args.get("date", default="")
    if date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return jsonify({"error": "date 格式应为 YYYY-MM-DD"}), 400
    files = sorted(REPORTS_DIR.glob("*.json"))
    if date:
        path = REPORTS_DIR / f"{date}.json"
        if path.exists():
            return jsonify(_read_json(path, {}))
        return jsonify(_cumulative_report(date, files))
    if not files:
        return jsonify(_cumulative_report("", files))
    return jsonify(_read_json(files[-1], {}))


@app.get("/api/logs")
def api_logs():
    limit = request.args.get("limit", default=200, type=int)
    limit = max(1, min(1000, limit))
    if not LOGS_PATH.exists():
        return jsonify({"lines": [], "total": 0})
    lines = LOGS_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    return jsonify({"lines": lines[-limit:], "total": len(lines)})


@app.get("/api/decision")
def api_decision():
    row = _last_jsonl(DECISIONS_PATH)
    if row is None:
        return jsonify({"decision": None})
    return jsonify(row)


@app.get("/api/queue")
def api_queue():
    try:
        data = queue_store.list_queue()
    except Timeout:
        return jsonify({"error": "queue.lock 被占用，稍后再试"}), 503
    return jsonify(data)


@app.post("/api/queue/resend")
def api_queue_resend():
    body = request.get_json(silent=True) or {}
    message_id = str(body.get("id") or "").strip()
    if not message_id:
        return jsonify({"error": "id 不能为空"}), 400
    message = queue_store.resend(message_id)
    if message is None:
        return jsonify({"error": "dead_letter 里没有这条消息"}), 404
    return jsonify({"ok": True, "message": message})


@app.post("/api/queue/<message_id>/cancel")
def api_queue_cancel(message_id):
    message_id = str(message_id or "").strip()
    if not message_id:
        return jsonify({"error": "id 不能为空"}), 400
    message = queue_store.cancel(message_id)
    if message is None:
        return jsonify({"error": "这条已经回了，撤不掉了"}), 409
    return jsonify({"ok": True, "message": message})


@app.post("/api/ask")
def api_ask():
    body = request.get_json(silent=True) or {}
    question = str(body.get("question") or "").strip()
    if not question:
        return jsonify({"error": "question 不能为空"}), 400
    if len(question) > MAX_QUESTION_CHARS:
        return jsonify({"error": f"question 不能超过 {MAX_QUESTION_CHARS} 字"}), 400
    # topic 和回复原话只是这一轮的上下文，不写进问句本身
    topic = str(body.get("topic") or "").strip()[:MAX_TOPIC_CHARS]
    reply = body.get("reply_to") or {}
    if not isinstance(reply, dict):
        return jsonify({"error": "reply_to 应包含 ts 和 text"}), 400
    reply_to = str(reply.get("text") or "").strip()[:MAX_QUESTION_CHARS]
    reply_ts = str(reply.get("ts") or "").strip()[:80]
    if bool(reply_to) != bool(reply_ts):
        return jsonify({"error": "回复原话必须同时带 ts 和 text"}), 400
    progress = progress_store.try_read_progress(timeout=1.0)
    if progress is None or progress.get("state") == progress_store.BUSY:
        message = queue_store.enqueue(question, topic, reply_to, reply_ts)
        return (
            jsonify(
                {
                    "queued": True,
                    "message_id": message["id"],
                    "answer": "我正忙，先把这句话记下了，等这一步跑完再看。",
                }
            ),
            202,
        )
    return jsonify(qa.ask(question, topic=topic, reply_to=reply_to, reply_ts=reply_ts))


@app.post("/api/feedback")
def api_feedback():
    body = request.get_json(silent=True) or {}
    content = str(body.get("content") or "").strip()
    if not content:
        return jsonify({"error": "content 不能为空"}), 400
    if len(content) > MAX_CONTENT_CHARS:
        return jsonify({"error": f"content 不能超过 {MAX_CONTENT_CHARS} 字"}), 400
    round_no = _current_round()
    event = stats_rules.record("feedback", "养育人反馈", round_no, note=content)
    return jsonify({"ok": True, "round": round_no, "event": event})


@app.post("/api/correct")
def api_correct():
    body = request.get_json(silent=True) or {}
    content = str(body.get("content") or "").strip()
    if not content:
        return jsonify({"error": "content 不能为空"}), 400
    if len(content) > MAX_CONTENT_CHARS:
        return jsonify({"error": f"content 不能超过 {MAX_CONTENT_CHARS} 字"}), 400
    round_no = _current_round()
    event = stats_rules.record("correct", "养育人纠正", round_no, note=content)
    return jsonify({"ok": True, "round": round_no, "event": event})


@app.get("/api/export")
def api_export():
    return send_file(
        io.BytesIO(export_bundle.build_zip()),
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"miluan_export_{datetime.now():%Y%m%d_%H%M%S}.zip",
    )


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    recovered = queue_recover.recover_queue()
    log.info("启动恢复：%s", recovered)
    nightwatch.start()
    app.run(host="127.0.0.1", port=5000, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

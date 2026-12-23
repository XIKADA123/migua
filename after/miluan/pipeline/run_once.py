from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from itertools import islice
from pathlib import Path

from miluan.core import activity
from miluan.core import capacity
from miluan.core import door
from miluan.llm import batch_api
from miluan.core import config
from miluan.harvest import channels
from miluan.harvest import curiosity
from miluan.harvest import filter
from miluan.harvest import forage
from miluan.harvest import interrupt
from miluan.harvest import meta_decide
from miluan.core import paths
from miluan.core import progress_store
from miluan.core import tasks as task_store
from miluan.harvest import queue_recover
from miluan.output import report
from miluan.core import step_policy
from miluan.core import stats_rules
from miluan.knowledge import wiki_compile
from miluan.knowledge import long_memory
from miluan.knowledge import visit
from miluan.knowledge import followup
from miluan.knowledge import feeds
from miluan.knowledge import answers
from miluan.knowledge import knowledge_store
from miluan.knowledge import questions
from miluan.knowledge import chat_memory
from miluan.pipeline import work

LOG_FILE = paths.LOG_PATH

# 一次唤醒跑一圈：先收上一轮没拉完的 Batch，再决策、按步推进、记事件、写日报；步骤顺序由元决策临时拼
SEED_FILES = {
    paths.EVENTS_PATH: "",
    paths.DECISIONS_PATH: "",
    paths.QUEUE_PATH: {"messages": [], "dead_letter": []},
    paths.BATCH_LEDGER_PATH: {"jobs": []},
    paths.KEYS_STATE_PATH: {"slots": {}},
    paths.MILESTONES_PATH: {"reached": []},
    paths.TASKS_PATH: {"version": 1, "tasks": []},
    paths.FEEDS_PATH: {"version": 1, "feeds": []},
    paths.ANSWERS_PATH: {"version": 1, "answers": []},
    paths.QUESTIONS_PATH: {"version": 1, "questions": []},
}

log = logging.getLogger("run_once")


def setup_logging() -> None:
    paths.ensure_runtime()
    formatter = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(formatter)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console)


def ensure_layout(dry_run: bool) -> list[str]:
    touched = []
    if dry_run:
        return touched
    paths.ensure_runtime()
    for path, seed in SEED_FILES.items():
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(seed, str):
            path.write_text(seed, encoding="utf-8")
        else:
            path.write_text(json.dumps(seed, ensure_ascii=False, indent=2), encoding="utf-8")
        touched.append(f"创建 {path.relative_to(paths.ROOT)}")
    return touched


def step_read_diet(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    sources = channels.sources()
    mode = "dry-run" if dry_run else "实跑"
    log.info(
        "食谱：%s，空转回访 %s 分钟，抓取源 %d 个（%s）",
        diet["character"]["name"],
        diet["wake"].get("idle_retry_minutes", 15),
        len(sources),
        mode,
    )
    if not sources:
        log.info("抓取源为空，照 channels.example.yaml 填一份 channels.local.yaml")
    return {"step": "read_diet", "detail": f"抓取源 {len(sources)} 个"}


def step_curiosity(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    snapshot = activity.current_snapshot() or {}
    result = curiosity.propose(diet, stats_rules.load_state(), snapshot.get("round", 0), dry_run)
    if context is not None:
        context["interests"] = result["interests"]
        context["curiosity_thought"] = result["thought"]
    queries = "、".join(item["query"] for item in result["interests"]) or "无"
    detail = f"念头：{result['thought'] or '无'}｜找：{queries}"
    return {"step": "curiosity", "detail": detail, "count": len(result["interests"]), "raw": result}


def step_forage(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    # 门禁只拦“出门”：锁上后屋里读书、编译、吃、歇着都照旧
    if door.locked():
        return {"step": "forage", "detail": "门禁锁着，没出门", "count": 0}
    depth = (context or {}).get("forage_depth") or "shallow"
    interests = (context or {}).get("interests") or []
    # 可行集给的上限才是真上限：累的时候只能翻几条，不能按深度表一直抓
    state = stats_rules.load_state()
    cap_view = capacity.evaluate(state, int(diet["work"]["chunk_chars"]))
    cap_items = int(cap_view["limits"]["forage_items"])
    if cap_items <= 0:
        return {"step": "forage", "detail": f"这轮觅不了食：{cap_view['summary']}", "count": 0}
    # 抓过的、打过分的、已成页的、账本里已有的，四条来源合起来才是完整去重集
    seen = (
        forage.known_links()
        | filter.seen_links()
        | {str(task.get("link") or "") for task in task_store.load()}
        | wiki_compile.compiled_links()
    )
    # 饿了又没存粮：待读名额不该把她饿死，抓到先登记，下一轮 auto_eat 才吃得上
    starving = (
        int((state.get("status") or {}).get("satiety") or 0) < stats_rules.PANTRY_EAT_THRESHOLD
        and stats_rules.pantry_of(state) <= 0
    )
    entries = list(islice(forage.iter_entries(diet, depth, interests, skip_links=seen), cap_items))
    registered = task_store.register_entries(entries, seen, dry_run, force=starving)
    queries = []
    for item in interests:
        query = str(item.get("query") or "")
        hits = [task for task in registered if task.get("query") == query]
        queries.append({"query": query, "count": len(hits), "titles": [hit.get("title") for hit in hits[:3]]})
    detail = f"深度 {depth}，候选 {len(entries)} 条，新登记任务 {len(registered)} 个"
    if queries:
        detail += "｜" + "、".join(f"{item['query']}→{item['count']}" for item in queries)
    samples = [
        {"title": item.get("title"), "source": item.get("source"), "link": item.get("link")}
        for item in registered[:8]
    ]
    return {"step": "forage", "detail": detail, "count": len(registered), "samples": samples, "queries": queries}


def step_feed(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    """养育人投喂：醒来、不累、且真饿或真好奇才动；睡着/累到就不碰，食物留着不催。"""
    if dry_run:
        return {"step": "feed", "detail": "dry-run 跳过投喂"}
    basket = feeds.pending()
    state = stats_rules.load_state()
    gate = stats_rules.fatigue_gate(state)
    if gate != "ok":
        if not basket:
            return {"step": "feed", "detail": "篮子里没有投喂"}
        return {"step": "feed", "detail": "她累了或在歇着，投喂先不动", "count": 0}
    # 上一轮读完但短评失败/没收口的投喂，趁门控正常补评；三次失败会自动收口，不卡在 taken
    retried = feeds.comment_pending(round_no)
    if not basket:
        detail = "篮子里没有投喂"
        if retried:
            detail += f"（补了 {retried} 条投喂短评）"
        return {"step": "feed", "detail": detail, "count": 0}

    status = state.get("status") or {}
    personality = state.get("personality") or {}
    satiety = int(status.get("satiety") or 0)
    curiosity = int(personality.get("curiosity") or 0)
    caution = int(personality.get("caution") or 0)
    stubborn = int(personality.get("stubbornness") or 0)
    # 不饿也不好奇就只是搁着，不算挑食，不记人格
    if satiety >= feeds.TASTE_SATIETY and curiosity < feeds.TASTE_CURIOSITY:
        return {"step": "feed", "detail": f"不饿也不好奇，篮子里还留 {len(basket)} 份", "count": 0}

    feed = basket[0]
    title = str(feed.get("title") or feed.get("url") or "")[:40]
    note = str(feed.get("note") or "").strip()

    # 固执高又没人说清这是什么：明确不碰，留痕但不记“合不合口”
    if stubborn >= feeds.STUBBORN_REFUSE and not note:
        feeds.mark(feed["id"], feeds.STATUS_REFUSED, round_no=round_no, action="refused", note="推荐语太空，没动")
        stats_rules.record("feed_refuse", "不碰投喂", round_no, note=title, extra={"feed_id": feed["id"]})
        return {"step": "feed", "detail": f"《{title}》没写清是什么，她没碰", "count": 0}

    # 审慎高先搁一轮，下一轮不再拦
    if caution >= feeds.CAUTION_HOLD and not int(feed.get("held_round") or 0):
        feeds.mark(
            feed["id"], None, round_no=round_no, action="held", note="先看看",
            held_round=max(1, int(round_no or 1)),
        )
        return {"step": "feed", "detail": f"《{title}》她先看看，没动", "count": 0}

    entry = {
        "title": str(feed.get("title") or ""),
        "link": feed.get("url"),
        "source": "养育人投喂",
        "why": note,
        "summary": "",
        "query": "",
    }
    # 收下就等于登记待读：绕过 40 条上限，账本里带上 feed_id，读完才知道该给谁留短评
    registered = task_store.register_entries([entry], force=True, feed_id=feed["id"])
    if not registered:
        feeds.mark(feed["id"], feeds.STATUS_BAD, round_no=round_no, action="bad", note="账本里已经有这条")
        return {"step": "feed", "detail": f"《{title}》账本里已经有了", "count": 0}

    task = registered[0]
    feeds.mark(feed["id"], feeds.STATUS_TAKEN, round_no=round_no, action="taken", note="收下了", task_id=task["id"])
    stats_rules.record(
        "feed_taste", "尝了投喂", round_no,
        note=title,
        extra={"feed_id": feed["id"], "task_id": task["id"]},
    )
    return {
        "step": "feed",
        "detail": f"收下《{title}》，登记待读，粮仓 +{stats_rules.PANTRY_PER_FORAGE}",
        "count": 1,
        "samples": [{"title": title, "link": feed.get("url")}],
    }


def _record_keeper_knowledge(record: dict, state: dict, round_no: int, **kwargs) -> None:
    # 养育人说法也进同一本认知账本，信任只加权这一路来源；账本出错不挡回答流程
    try:
        knowledge_store.record_keeper_answer(
            record,
            state,
            base_dir=knowledge_store.base_dir_near(answers.MEMORY_PATH),
            round_no=round_no,
            **kwargs,
        )
    except Exception:
        log.warning("养育人说法入账失败：%s", record.get("id"), exc_info=True)


def step_answer(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    """养育人回应了她的问题：醒来、不累才读，一轮只读一条，睡着不动。"""
    if dry_run:
        return {"step": "answer", "detail": "dry-run 跳过回答账本", "count": 0}
    state = stats_rules.load_state()
    gate = stats_rules.fatigue_gate(state)
    if gate != "ok":
        return {"step": "answer", "detail": "她累了或在歇着，回答先搁着", "count": 0}
    rows = answers.pending()
    if not rows:
        return {"step": "answer", "detail": "没有等她读的回答"}
    record = rows[0]
    if record.get("kind") == answers.KIND_REVISION:
        result = _read_revision(record, state, round_no)
    else:
        result = _read_answer(record, state, round_no)
    # 她读完判完，关联的问题就算处理过了，前端不再挂“等她读”
    if result.get("read"):
        qid = record.get("question_id")
        if qid:
            questions.read(qid)
    return result


def _read_answer(record: dict, state: dict, round_no: int) -> dict:
    try:
        judged = answers.judge_answer(record, state)
    except Exception as exc:
        log.warning("回答判读失败：%s", exc)
        return {"step": "answer", "detail": "回答判读失败，留着下轮再读", "count": 0}
    if not judged:
        return {"step": "answer", "detail": "回答判读没结果，留着下轮再读", "count": 0}

    verdict = judged["verdict"]
    reply = judged["reply"]
    # 她多当真，看这句话在她心里有多重，而不是看它走哪条通道
    weight = questions.weight_of(questions.get(str(record.get("question_id") or "")) or {})
    delta = answers.trust_delta(verdict, state.get("personality") or {}, weight)
    trust_now = stats_rules.trust_of(state)
    belief = answers.belief_of(trust_now + delta)
    landed = None
    if belief == "believe":
        # 真信了才落地：短的进旧简，长的只记待编，这轮不编页
        landed = answers.land(record, round_no)
        kind, label = "answer_believe", "信了养育人的回答"
    elif belief == "doubt":
        kind, label = "answer_doubt", "疑了养育人的回答"
    else:
        # 将信将疑也留痕：进旧简但标「存疑」，长期记忆才有东西可凝
        landed = answers.land(record, round_no, "存疑")
        kind, label = "answer_unsure", "将信将疑"

    stats_rules.record(
        kind,
        label,
        round_no,
        note=str(record.get("answer") or "")[:200],
        trust=delta,
        extra={"answer_id": record.get("id"), "verdict": verdict, "belief": belief, "landed": landed},
    )
    answers.mark(
        record["id"],
        answers.STATUS_READ,
        verdict=verdict,
        belief=belief,
        trust_delta=delta,
        reply=reply,
        landed=landed,
        read_ts=progress_store.now_iso(),
    )
    _record_keeper_knowledge(record, state, round_no, verdict=verdict)
    if reply:
        chat_memory.append("assistant", reply)
    detail = f"读了回答「{str(record.get('query') or '')[:16]}」：{verdict}，信任 {trust_now}→{trust_now + delta}（{belief}）"
    if landed == "memory":
        detail += "，进了旧简"
    elif landed == "compile_backlog":
        detail += "，太长，只记待编"
    return {"step": "answer", "detail": detail, "count": 1, "read": True, "raw": {"verdict": verdict, "belief": belief}}


def _read_revision(record: dict, state: dict, round_no: int) -> dict:
    old = answers.get(record.get("revise_of") or "") or {}
    if not old:
        answers.mark(record["id"], answers.STATUS_DISPUTED, note="旧条找不到了", read_ts=progress_store.now_iso())
        return {"step": "answer", "detail": "更正找不到原条，先挂着", "count": 0}
    try:
        judged = answers.judge_revision(record, old, state)
    except Exception as exc:
        log.warning("更正判读失败：%s", exc)
        return {"step": "answer", "detail": "更正判读失败，留着下轮再读", "count": 0}
    if not judged:
        return {"step": "answer", "detail": "更正判读没结果，留着下轮再读", "count": 0}

    attitude = judged["attitude"]
    reply = judged["reply"]
    # 改口有信用代价：第一次 −4，同一主题第二次 −6
    cost = 6 if answers.revisions_on(record.get("topic") or "", exclude_id=record["id"]) else 4
    trust_now = stats_rules.trust_of(state)
    if attitude == "accept":
        answers.mark(old["id"], answers.STATUS_SUPERSEDED, superseded_by=record["id"], note="后被更正")
        # 旧说法作废：旧简/待编里的旧条撤掉，已编成页的把那页的来源换成新条
        answers.drop_landed(old["id"])
        wiki_compile.retarget_answers(old["id"], record["id"])
        landed = answers.land(record, round_no)
        answers.mark(
            record["id"],
            answers.STATUS_READ,
            verdict=attitude,
            belief=answers.belief_of(trust_now - cost),
            trust_delta=-cost,
            reply=reply,
            landed=landed,
            read_ts=progress_store.now_iso(),
        )
        _record_keeper_knowledge(record, state, round_no, attitude=attitude, old_answer_id=old.get("id") or "")
        kind, label, detail = "answer_revise_accept", "接受更正", f"接受更正，旧条划掉，信用 −{cost}"
    elif attitude == "resist":
        answers.mark(
            record["id"],
            answers.STATUS_DISPUTED,
            verdict=attitude,
            trust_delta=-cost,
            reply=reply,
            note="待考",
            read_ts=progress_store.now_iso(),
        )
        _record_keeper_knowledge(record, state, round_no, attitude=attitude, old_answer_id=old.get("id") or "")
        kind, label, detail = "answer_revise_resist", "拒绝更正", f"不肯改口，新说法挂旁边待考，信用 −{cost}"
    else:
        answers.mark(old["id"], answers.STATUS_DISPUTED, note="两说存疑", disputed_by=record["id"])
        answers.mark(
            record["id"],
            answers.STATUS_DISPUTED,
            verdict=attitude,
            trust_delta=-cost,
            reply=reply,
            note="存疑",
            read_ts=progress_store.now_iso(),
        )
        _record_keeper_knowledge(record, state, round_no, attitude=attitude, old_answer_id=old.get("id") or "")
        kind, label, detail = "answer_revise_unsure", "更正存疑", f"两说并列存疑，信用 −{cost}"

    stats_rules.record(
        kind,
        label,
        round_no,
        note=str(record.get("answer") or "")[:200],
        trust=-cost,
        extra={"answer_id": record.get("id"), "old_id": old.get("id"), "attitude": attitude},
    )
    if reply:
        chat_memory.append("assistant", reply)
    return {"step": "answer", "detail": detail, "count": 1, "read": True, "raw": {"attitude": attitude}}


def step_question(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    """她主动开口：真需要他答的挂进账本等他答，只想说的话只留在对话流。
    和觅食搜索词解耦，克制频率，睡着/累到不动。"""
    if dry_run:
        return {"step": "question", "detail": "dry-run 跳过开口", "asked": False}
    state = stats_rules.load_state()
    gate = stats_rules.fatigue_gate(state)
    if gate != "ok":
        return {"step": "question", "detail": "她累了或在歇着，不开口", "asked": False}
    result = questions.propose(state, round_no, dry_run)
    if not result.get("asked"):
        return {"step": "question", "detail": result.get("detail") or "她这次没想开口", "asked": False}
    record = result["question"]
    kind = questions.kind_of(record)
    # 两种口子都进对话流；ask 那条才会在对话页挂出回答入口
    chat_memory.append("assistant", str(record.get("question") or ""))
    event_kind, label = "question_ask", "主动问了养育人"
    if kind == questions.KIND_CHAT:
        event_kind, label = "question_chat", "主动搭话"
    stats_rules.record(
        event_kind,
        label,
        round_no,
        note=str(record.get("question") or "")[:200],
        extra={"question_id": record.get("id"), "topic": record.get("topic"), "weight": questions.weight_of(record)},
    )
    return {"step": "question", "detail": result["detail"], "asked": True, "count": 1, "raw": record}


def step_sweep(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    """养育人晾着没接话的已读问题：连看几轮还没动静就自动收起，她对他的开放降一格。
    这步不耗神、睡着也跑——别让对话角落越堆越多。"""
    if dry_run:
        return {"step": "sweep", "detail": "dry-run 跳过清理", "dismissed": 0}
    latest_user_ts = None
    try:
        for row in reversed(chat_memory.history(50)):
            if row.get("role") == "user" and row.get("ts"):
                latest_user_ts = row["ts"]
                break
    except Exception:
        latest_user_ts = None
    result = questions.sweep_stale(latest_user_ts)
    for row in result.get("dismissed") or []:
        stats_rules.record(
            "question_ignored",
            "晾着没接话，开放降了",
            round_no,
            note=str(row.get("question") or "")[:200],
            trust=-1,
            extra={"question_id": row.get("id"), "auto": True},
        )
    count = len(result.get("dismissed") or [])
    detail = f"清掉 {count} 条晾着没接话的" if count else "没有晾着的旧问题"
    return {"step": "sweep", "detail": detail, "dismissed": count, "touched": result.get("touched", 0)}


def step_work(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    result = work.run(diet, context or {}, round_no, dry_run)
    if not result.get("task_id"):
        detail = "没有要读的任务"
    else:
        title = str(result.get("title") or "")[:30]
        detail = f"《{title}》{result['chunk_done']}/{result['chunk_total']}，这轮读 {result['chunks_read']} 块"
        if result.get("prepared"):
            detail = "取正文并切块，" + detail
        if result.get("paused"):
            detail += "，没读完，下次接着"
        if result.get("error"):
            detail += f"，{result['error']}"
        if result.get("budget") == 0:
            detail += f"，{result.get('capacity') or '这轮可行集为 0'}"
        # 投喂的东西切块全读完才评：短评和“合不合口”同一次小模型调用
        if not dry_run and result.get("ready") and result.get("feed_id"):
            try:
                comment = feeds.comment_on(result["feed_id"], result["task_id"], round_no)
                if comment:
                    detail += f"，给投喂留了句「{comment}」"
            except Exception:
                log.exception("投喂短评失败，不影响这一轮")
    return {"step": "work", "detail": detail, "count": result.get("chunks_read") or 0, "raw": result}


def step_filter(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    result = filter.run_filter(diet, dry_run)
    detail = (
        f"候选 {result['candidates']}，跳过 {result['skipped']}，"
        f"送批 {result['capped']}，阈值 {result['threshold']}"
    )
    if result.get("job_id"):
        detail += f"，job {result['job_id']}"
    if result.get("mock"):
        detail += f"（{result['mock']}）"
    if result.get("error"):
        detail += f"，{result['error']}"
    if result.get("blocked"):
        detail += f"，{result['blocked']}"
    return {"step": "filter", "detail": detail, "raw": result}


def step_compile(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    # 没有读完的任务、也没有筛选遗留的待编摘要就早点退出，免得每轮都重算可行集
    if not task_store.ready_tasks() and wiki_compile.pending_count() <= 0:
        return {"step": "compile", "detail": "没有要编的"}
    # 编译前用最新三围重算可行集：专注被读磨到 0 就编不了
    cap = capacity.evaluate(stats_rules.load_state(), int(diet["work"]["chunk_chars"]))
    limit = min(int(diet["compile"]["max_tasks_per_run"]), int(cap["limits"]["compile_pages"]))
    if limit <= 0:
        return {"step": "compile", "detail": f"这轮编不了：{cap['summary']}", "raw": {"skipped": True}}
    task_result = wiki_compile.run_task_compile(diet, dry_run, limit=limit)
    remaining = max(0, limit - int(task_result.get("compiled") or 0))
    result = wiki_compile.run_compile(diet, dry_run, limit=remaining)
    result["compiled"] = int(result.get("compiled") or 0) + int(task_result.get("compiled") or 0)
    result["task_compile"] = task_result
    detail = f"通过 {result['kept']}，已编 {result['already']}，新编 {result['compiled']}"
    if task_result.get("ready"):
        detail += f"（读完整理 {task_result['compiled']}/{task_result['ready']}）"
    if dry_run:
        detail += f"，dry-run 将编 {result['would_compile']}"
    if result["failed"] or task_result.get("failed"):
        detail += f"，失败 {result['failed'] + task_result.get('failed', 0)}"
    return {"step": "compile", "detail": detail, "raw": result}


def step_backlog(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    # 养育人说太长的那些攒在待编里，一轮最多编一条，编完从待编里拿掉
    pending = len(answers.backlog_entries(0))
    if not pending:
        return {"step": "backlog", "detail": "没有等着编的回答", "count": 0}
    result = wiki_compile.run_answer_compile(diet, dry_run, limit=1)
    detail = f"待编 {result['backlog']} 条，编成 {result['compiled']} 页"
    if dry_run:
        detail += f"，dry-run 将编 {result.get('would_compile', 0)}"
    if result.get("failed"):
        detail += f"，失败 {result['failed']}"
    if result.get("compiled"):
        stats_rules.record(
            "compile",
            "编译完成",
            round_no,
            note="据养育人说的回答",
            dose=int(result["compiled"]),
        )
    return {"step": "backlog", "detail": detail, "count": result.get("compiled") or 0, "raw": result}


def step_visit(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    return visit.run(dry_run)


def step_memory(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    return long_memory.run(dry_run)


def step_followup(diet: dict, dry_run: bool, context: dict | None = None, round_no: int = 0) -> dict:
    return followup.run(dry_run)


# 事件 dose 取本轮真实发生量：觅食条数、编译页数、通过条数，不能一律按 1 计
def record_round_stats(round_no: int, batch_fetch: dict | None, steps: list[dict], decision: dict) -> None:
    for item in (batch_fetch or {}).get("jobs", []):
        stats_rules.record(
            "batch_result",
            "筛选结果回收",
            round_no,
            note=f"通过 {item.get('kept', 0)} 条",
            ts=item.get("result_ts"),
            extra={"batch_job_id": item.get("job_id"), "submit_ts": item.get("submit_ts")},
            dose=max(1, int(item.get("kept") or 0)),
        )

    by_name = {item["step"]: item for item in steps}
    forage_step = by_name.get("forage") or {}
    if forage_step.get("count"):
        stats_rules.record(
            "forage", "觅食完成", round_no,
            note=f"{forage_step['count']} 条",
            dose=int(forage_step["count"]),
        )

    filter_step = (by_name.get("filter") or {}).get("raw") or {}
    if filter_step.get("job_id"):
        stats_rules.record("filter_submit", "提交筛选", round_no, note=filter_step["job_id"])

    compile_step = (by_name.get("compile") or {}).get("raw") or {}
    if compile_step.get("compiled"):
        stats_rules.record(
            "compile", "编译完成", round_no,
            note=f"{compile_step['compiled']} 页",
            dose=int(compile_step["compiled"]),
        )

    visit_step = by_name.get("visit") or {}
    if visit_step.get("visited"):
        note = str((visit_step.get("raw") or {}).get("note") or "")[:200]
        stats_rules.record("visit", "回看旧话", round_no, note=note)

    followup_step = by_name.get("followup") or {}
    if followup_step.get("said"):
        note = str((followup_step.get("raw") or {}).get("text") or "")[:200]
        stats_rules.record("followup", "接着说", round_no, note=note)

    curiosity_step = (by_name.get("curiosity") or {}).get("raw") or {}
    if curiosity_step.get("thought") or curiosity_step.get("interests"):
        stats_rules.record(
            "curiosity",
            "主动好奇",
            round_no,
            note=str(curiosity_step.get("thought") or "")[:200],
            extra={"interests": [item.get("query") for item in curiosity_step.get("interests") or []]},
            dose=max(1, len(curiosity_step.get("interests") or [])),
        )

    if decision.get("should_reflect") and decision.get("inner_monologue"):
        stats_rules.record("reflect", "自我反思", round_no, note=str(decision["inner_monologue"])[:200])

    # 醒着、能动，整轮却什么都没做：这算她主动歇着；疲惫仍然只靠睡恢复
    state = stats_rules.load_state()
    status = state.get("status") or {}
    drained = any(int(status.get(key) or 0) <= 0 for key in ("satiety", "focus"))
    if stats_rules.fatigue_gate(state) == "ok" and not drained and _round_idle(steps):
        stats_rules.record("rest", "歇着", round_no, note="这轮没读、没觅食、也没接话")


def _round_idle(steps: list[dict]) -> bool:
    """整轮没有任何产出才算“歇着”，别把空转的技术性 0 读成休息。"""
    by_name = {item["step"]: item for item in steps}
    if (by_name.get("answer") or {}).get("read"):
        return False
    if (by_name.get("question") or {}).get("asked"):
        return False
    if int((by_name.get("work") or {}).get("count") or 0) > 0:
        return False
    if int((by_name.get("forage") or {}).get("count") or 0) > 0:
        return False
    if int(((by_name.get("compile") or {}).get("raw") or {}).get("compiled") or 0) > 0:
        return False
    if int((by_name.get("backlog") or {}).get("count") or 0) > 0:
        return False
    if int((by_name.get("curiosity") or {}).get("count") or 0) > 0:
        return False
    if ((by_name.get("filter") or {}).get("raw") or {}).get("job_id"):
        return False
    if (by_name.get("visit") or {}).get("visited"):
        return False
    if (by_name.get("followup") or {}).get("said"):
        return False
    if int(((by_name.get("memory") or {}).get("raw") or {}).get("changed") or 0) > 0:
        return False
    return True


def run_round(dry_run: bool) -> dict:
    diet = config.load_diet()
    layout = ensure_layout(dry_run)
    if not dry_run:
        # 旧版本毫秒 id 撞号会让同一 id 的任务互相覆盖，开跑前先修一遍
        repaired = task_store.ensure_unique_ids()
        if repaired:
            layout.append(f"修复 {repaired} 条重复任务 id")
    summary = {"dry_run": dry_run, "layout": layout, "steps": []}

    with progress_store.hold_progress() as progress:
        # 锁在手里说明没别的执行流，此刻还 BUSY 只能是上次被杀留下的
        if progress["state"] == progress_store.BUSY:
            log.warning("上次停在 BUSY，锁已拿到，按崩溃残留改判 IDLE")
            progress["state"] = progress_store.IDLE

        previous_wake = progress.get("last_wake_ts")
        elapsed_hours = 0.0
        if previous_wake:
            try:
                prev = datetime.fromisoformat(str(previous_wake))
                if prev.tzinfo is None:
                    prev = prev.astimezone()
                elapsed_hours = max(0.0, (datetime.now().astimezone() - prev).total_seconds() / 3600)
            except ValueError:
                elapsed_hours = 0.0

        progress["round"] = int(progress.get("round", 0)) + 1
        progress["state"] = progress_store.BUSY
        progress["partial"] = False
        progress["paused"] = False
        progress["interrupted"] = False
        progress["dry_run"] = dry_run
        progress["last_wake_ts"] = progress_store.now_iso()
        progress["current_step"] = None
        progress["step_index"] = 0
        progress["step_total"] = 0
        progress["step_started_ts"] = None
        progress["last_step"] = None
        summary["round"] = progress["round"]
        log.info("第 %s 轮开始：SLEEPING/IDLE → BUSY", progress["round"])

        activity.begin_round(progress["round"], dry_run)
        progress_store.flush_progress(progress)

        error_text = None
        current_step = None
        try:
            if not dry_run:
                # 上一轮结束时若已经没活可干，这段间隔就是睡着；睡着才回疲惫
                before = stats_rules.load_state()
                sleeping = bool(progress.get("asleep_after_round")) or stats_rules.fatigue_gate(before) != "ok"
                decay = stats_rules.record_decay(progress["round"], sleeping=sleeping)
                if decay:
                    log.info("%s：%s", decay["label"], decay["deltas"])
                eaten = stats_rules.auto_eat(progress["round"])
                if eaten:
                    summary["eat"] = eaten
                    log.info("吃存粮：%s", eaten.get("note"))

            if batch_api.pending_jobs():
                if dry_run:
                    log.info("dry-run：有未完成 Batch job，跳过拉取")
                else:
                    summary["batch_fetch"] = filter.fetch_pending(diet)
                    log.info("Batch 收尾：%s", summary["batch_fetch"])

            open_tasks = task_store.open_summary()
            ready_count = len(task_store.ready_tasks())
            state_snapshot = stats_rules.load_state()
            capacity_view = capacity.evaluate(state_snapshot, int(diet["work"]["chunk_chars"]))
            read_budget = min(
                int(diet["work"]["read_chunks_per_wake"]),
                int(capacity_view["limits"]["read_chunks"]),
            )
            decision_result = meta_decide.decide(
                state_snapshot,
                stats_rules.read_events(),
                len(filter.collect_candidates()),
                elapsed_hours,
                bool(batch_api.pending_jobs()),
                progress["round"],
                dry_run,
                uncompiled=0 if dry_run else wiki_compile.pending_count(),
                last_visit_hours=visit.last_visit_age_hours(),
                open_tasks=open_tasks,
                read_budget=read_budget,
                ready_tasks=ready_count,
                capacity=capacity_view,
            )
            decision = decision_result["decision"]
            summary["decision"] = decision
            summary["decision_fallback"] = decision_result["fallback"]
            summary["capacity"] = capacity_view
            activity.set_decision(decision)
            log.info("可行集：%s", capacity_view["summary"])
            log.info(
                "元决策：觅食=%s 深度=%s 编译=%s 反思=%s 回看=%s 读=%s/%s 语气=%s",
                decision["should_forage"],
                decision["forage_depth"],
                decision["should_compile"],
                decision["should_reflect"],
                decision["should_visit"],
                decision["read_choice"],
                decision["read_chunks"],
                decision["tone"],
            )

            gate = capacity_view.get("gate") or "ok"
            # 又累又饿、粮仓见底：应急觅食由代码强制，别让模型一句“不想动”把人饿死
            if gate != "ok" and int(capacity_view["limits"]["forage_items"]) > 0:
                decision["should_forage"] = True
                decision["forage_depth"] = "shallow"
                # 同一场觉里只准应急出去一次，吃完就睡
                progress["emergency_round_ts"] = progress.get("last_wake_ts")
            steps = [step_read_diet, step_feed, step_sweep, step_answer, step_question, step_work]
            if decision["should_forage"]:
                if gate == "ok":
                    steps.append(step_curiosity)
                steps.append(step_forage)
            # 读完正文的任务直接进编译：只要有 ready_compile 就编，不再等模型点头
            if gate == "ok":
                steps.append(step_compile)
            # 待编的长回答同样吃专注，累到门控线以上就不编
            if gate == "ok":
                steps.append(step_backlog)
            if decision["should_visit"] and gate == "ok":
                steps.append(step_visit)
            if gate == "ok":
                steps.append(step_followup)
                steps.append(step_memory)
            progress["step_total"] = len(steps)

            for index, step in enumerate(steps, 1):
                current_step = step.__name__.removeprefix("step_")
                progress["current_step"] = current_step
                progress["step_index"] = index
                progress["step_started_ts"] = progress_store.now_iso()
                progress_store.flush_progress(progress)
                activity.step_start(current_step)

                result = step(diet, dry_run, decision, progress["round"])
                result["interruptible"] = step_policy.can_interrupt(current_step)
                summary["steps"].append(result)
                activity.step_done(current_step, result)

                if current_step == "work" and (result.get("raw") or {}).get("paused"):
                    progress["paused"] = True

                progress["last_step"] = current_step
                progress["current_step"] = None
                progress["step_started_ts"] = None
                progress_store.flush_progress(progress)
                if not dry_run and interrupt.checkpoint(current_step, result["interruptible"], summary):
                    progress["interrupted"] = True
                    progress["partial"] = True
                    break
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            log.exception("第 %s 轮异常中断", progress.get("round"))
            summary["error"] = error_text
            progress["interrupted"] = True
            progress["partial"] = True
            if current_step:
                activity.step_failed(current_step, error_text)
        finally:
            progress["current_step"] = None
            progress["step_started_ts"] = None

            if not dry_run:
                # 事件追加不可打断，借 current_step 把语义标出来，前端才显示“正在落账”
                progress["current_step"] = "events_append"
                progress_store.flush_progress(progress)
                try:
                    record_round_stats(
                        progress["round"],
                        summary.get("batch_fetch"),
                        summary["steps"],
                        summary.get("decision") or {},
                    )
                except Exception:
                    log.exception("事件写入失败，状态可能与事件流不一致")
                    summary["stats_error"] = True

                try:
                    # 记下“这一轮之后还有没有活”，下一段间隔才知道按睡还是按醒结算
                    final_cap = capacity.evaluate(
                        stats_rules.load_state(), int(diet["work"]["chunk_chars"])
                    )
                    final_limits = final_cap["limits"]
                    progress["asleep_after_round"] = final_cap["gate"] != "ok" or not (
                        final_limits.get("read_chunks")
                        or final_limits.get("compile_pages")
                        or final_limits.get("forage_items")
                    )
                except Exception:
                    log.exception("判定睡前状态失败，按醒着处理")
                    progress["asleep_after_round"] = False

                progress["current_step"] = "report_build"
                progress_store.flush_progress(progress)
                try:
                    summary["report"] = report.write_report(
                        summary, progress["round"], bool(progress.get("partial"))
                    ).name
                except Exception:
                    log.exception("日报写入失败")

            progress["current_step"] = None
            progress["state"] = progress_store.SLEEPING
            activity.end_round(bool(progress.get("partial")), summary.get("report"), error_text)
            progress_store.flush_progress(progress)
            log.info("第 %s 轮结束：BUSY → SLEEPING", progress["round"])

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="麋鸹单轮唤醒")
    parser.add_argument("--dry-run", action="store_true", help="只走流程，不写 state/wiki/events")
    args = parser.parse_args()

    setup_logging()
    log.info("唤醒开始%s", "（dry-run）" if args.dry_run else "")
    if args.dry_run:
        log.info("dry-run：不写 state/wiki/events，不提交 Batch；progress.json 作为游标仍会推进")

    if not args.dry_run:
        ensure_layout(False)
        recovered = queue_recover.recover_queue()
        log.info("启动恢复：%s", recovered)
    else:
        log.info("dry-run 跳过队列恢复")

    try:
        summary = run_round(args.dry_run)
    except progress_store.ProgressBusy:
        log.error("另一个执行流还在跑，本轮直接退出")
        return 1
    except FileNotFoundError as exc:
        log.error("%s", exc)
        return 1

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

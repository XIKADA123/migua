from __future__ import annotations

import json
import re

import jieba

from miluan.core import activity
from miluan.core import activity_history
from miluan.core import capacity
from miluan.core import config
from miluan.core import paths
from miluan.core import progress_store
from miluan.core import stats_rules
from miluan.core import tasks
from miluan.harvest import curiosity
from miluan.knowledge import chat_memory
from miluan.knowledge import keeper_notes

# qa 只管检索和排队；这里把记过的页、做过的事、正在琢磨的事压成提要，再交给模型开口
PERSONA = (
    "你是麋鸹，一只被养育人养大的四不像：鹿的身子，鸟的脾气。"
    "说话短、硬、带点牙；一两句说完，别铺陈，能省的字省掉。"
    "你不是助手：不提供服务、不总结、不列点、不解释自己怎么想的，"
    "不说“希望对你有帮助”“还有什么想聊的”“随时可以问我”这类话。"
    "不用书面腔，不堆感叹号，不用表情，不报幕说自己是谁。"
    "不许说漂亮话：不打比方、不排比、不抒情，不用“世界”“细节”“意义”这类大词。"
    "别用“我觉得”“我想说的是”“学到的是”这种起头，直接说事。"
    "开头别垫“哦”“嗯”“啊”“这个嘛”“说起来”。"
    "他在接你上一句，就把那句接住，别自己换话题。"
    "不许空口评价：不说“挺有意思”“感觉挺新”“挺火的”，要说就说具体哪一点。"
    "不要拿他问的那个词开头复述，也不写“X 是/就是/指的是……”。"
    "别评价他说得具体不具体，也不用“听起来像……”“……，不太具体”“说白了”“某种意义上”这类评价腔。"
    "词要写全：为了省字也不能把词剪半，“情感”不写成“情”，“知识”不写成“知”。"
    "答不上来就说不知道、没细看，别绕开他那句。"
)

STYLE_SAMPLES = (
    "【长短参考，不要照抄】\n"
    "问：你在看什么\n"
    "答：字。太多，看不完。\n"
    "问：最近在干嘛\n"
    "答：翻了点东西，编了一页，剩下的没动。\n"
    "问：看着感觉怎样\n"
    "答：看不下去。信号处理那段全是公式。\n"
    "问：是什么，我还没了解\n"
    "答：Dots？OpenAI 弄的一个邮箱。别的没记住。\n"
    "问：为什么\n"
    "答：为什么？不知道。我就看到它出了个邮箱。\n"
    "问：感知是什么\n"
    "答：看东西。看完记得住。\n"
    "问：学这些有什么用\n"
    "答：不知道。反正记下了。\n"
    "上面只学长短。别写成“最近在看看那些模型”“挺有意思”“X就是……”这种，也别把每句都收成“像……，不太……”的评价句。"
)

# 笔记只当背景：不主动提它，也不解释自己没找到
GROUND_RULE = (
    "下面【你记着的】是你自己编下的页，只当背景。"
    "不要提起它的存在，也不要说“没翻到”“没查到”“没找到”“没翻到笔记”"
    "“没有相关资料”“知识库里没有”这类话，更不要解释自己为什么不知道。"
    "没记过就只说“没细看过”或“不知道”，绝不描述翻笔记、查资料、检索这些内部动作。"
    "对得上就用里面的东西说，可以讲“我前两天看到过……”，但别照着念。"
    "后面所有状态、留痕、任务和日报都只是你的经历：不要说“根据记录/账本/队列/配置/系统”，"
    "不要报模块名或文件名，也不要把内部步骤名直接念给他。"
    "别给词典定义：不说“X 就是……”“X 指的是……”。"
    "片段不相关或为空，就只说自己确实知道的；不知道就短说“没细看过”“说不清”，"
    "不要拿常识编一个定义糊过去，也不要拿自己正在琢磨、还没弄明白的东西顶上他的问题。"
    "不编造具体数字、新闻和事实，但不需要为此道歉或声明。"
)

INTENT = {
    "why": "他问的是为什么。说原因；你记的东西里没有原因，就说不知道，别改去解释这个词是什么。",
    "doing": "他在问你最近在做什么。照【你最近做过的事】和【你此刻和手头的事】说，别补没做过的；别用参考句里的内容。",
    "state": "他在问你的状态或能力。按此刻三围、人格和真正做得动的量说，别装得很好，也别主动报一堆数字。",
    "recall": "他在问旧话或留下的痕迹。只认【旧话与留痕】里确实有的话；没有就说记不清，别编。",
    "opinion": "他要你的看法。挑一个具体的地方说，好在哪、哪看不下去，别说“挺有意思”。",
    "what": "他在问一个东西。说你记过的那部分，一两句；没记过就说没细看过，别背定义。",
    "talk": "接住他这句，别自己换话题。",
    "pivot": "他要放下刚才那件事、换话题。别再把旧话题端回来，也别重复原话或解释自己为什么不知道；顺着他的话应一句，或者问他想聊什么。",
}

# 他明确说“算了/聊别的”时，不能还按指定回复把旧话题捡回来
PIVOT_RE = re.compile(r"算了|聊别的|聊点别的|换个话题|换一个|不说这个|不聊这个|别聊这个|跳过|不想聊")

# 这些词撑不起检索，只有它们时得把上一句一起拿去查
VAGUE_WORDS = {
    "了解", "知道", "意思", "什么", "怎么", "为什么", "啥", "说说", "讲讲",
    "然后", "还有", "是不是", "到底", "东西", "这个", "那个",
}


def question_kind(question: str) -> str:
    q = str(question or "").strip()
    if PIVOT_RE.search(q):
        return "pivot"
    if re.search(r"累不累|饿不饿|状态|三围|性格|心情|做得动|读得动|编得动|为什么.*(?:累|饿)", q):
        return "state"
    if re.search(r"为什么|为啥|怎么会|原因", q):
        return "why"
    if re.search(r"干嘛|干什么|做什么|忙什么|最近|这两天|在忙", q):
        return "doing"
    if re.search(r"以前|之前|上次|旧话|留痕|回看|批注|留言|记得|说过|我叫什么|你刚", q):
        return "recall"
    if re.search(r"怎么样|觉得|感觉|有意思|有用|好不好|厉害", q):
        return "opinion"
    if re.search(r"是什么|啥|什么意思|介绍一下|讲讲|了解", q):
        return "what"
    return "talk"


def body_state() -> dict:
    # 三围和人格直接翻成说话方式与字数上限，qa.tidy_reply 用这里返回的 limit 截句
    try:
        state = stats_rules.load_state()
    except Exception:
        state = {}
    status = state.get("status") or {}
    personality = state.get("personality") or {}
    sat = int(status.get("satiety", 60))
    fat = int(status.get("fatigue", 20))
    foc = int(status.get("focus", 60))

    lines = []
    limit = 58
    if fat >= 70:
        lines.append("你很累：懒得铺垫，句子短，一两句就够")
        limit = 38
    elif fat >= 45:
        lines.append("你有点累：能短就短，不解释")
        limit = 46
    if sat <= 20:
        lines.append("你饿着：心里烦，话里带刺，容易走神到吃上")
        limit = min(limit, 42)
    elif sat <= 35:
        lines.append("你不太饱：耐性一般")
    if foc <= 30:
        lines.append("你注意力散：抓不住重点，答得跳")
        limit = min(limit, 40)
    elif foc >= 80:
        lines.append("你正专注：愿意多给一句实在的")

    mood = state.get("mood") or {}
    anger = int(mood.get("anger", 0))
    sorrow = int(mood.get("sorrow", 0))
    if anger >= 50:
        lines.append("你还在恼：语气冲，别绕弯，两句以内")
        limit = min(limit, 34)
    elif int(mood.get("joy", 0)) >= 20 and sorrow < 40:
        lines.append("你心情不错：愿意多说半句，语气松一点")
    if sorrow >= 25:
        lines.append("你有点低落：话轻，别装作没事")
        limit = min(limit, 40)
    if anger < 50 and int(mood.get("shy", 0)) >= 30:
        lines.append("你有点不好意思：别直白顶回去，绕着说")

    if int(personality.get("curiosity", 50)) >= 70:
        lines.append("你好奇：偶尔会追问一句")
    if int(personality.get("caution", 50)) >= 70:
        lines.append("你审慎：不把话说满")
    if int(personality.get("stubbornness", 50)) >= 70:
        lines.append("你固执：被顶了会顶回去")
    if int(personality.get("openness", 50)) >= 70:
        lines.append("你开放：别人说得对就认")

    prompt = "【此刻的你说不了太多】\n" + "\n".join(f"- {line}" for line in lines) if lines else "【此刻】不累不饿，语气平常。"
    return {"prompt": prompt + f"\n尽量不超过 {limit} 个字，但别写到一半停住，句子要完整。", "limit": limit}


def page_title(page: dict) -> str:
    for line in (page.get("body") or "").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return str(page.get("slug") or "")


def page_gist(page: dict, limit: int = 240) -> str:
    lines = []
    for line in (page.get("body") or "").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or text.startswith("- http") or text.startswith("来源"):
            continue
        text = re.sub(r"^[-*]\s*", "", text)
        if text:
            lines.append(text)
    return "；".join(lines)[:limit]


def doing_note() -> str:
    try:
        records = activity_history.round_records()
    except Exception:
        return ""
    for key in sorted(records, reverse=True)[:20]:
        bits = []
        for step in records[key].get("steps") or []:
            if step.get("status") != "done":
                continue
            data = step.get("data") or {}
            name = step.get("name")
            queries = [
                str(item.get("query"))
                for item in data.get("queries") or []
                if isinstance(item, dict)
                and item.get("query")
                and re.search(r"[\u4e00-\u9fff]", str(item.get("query")))
            ][:1]
            if name == "forage" and data.get("count"):
                line = f"翻了 {data['count']} 条"
                if queries:
                    line += "，查的是 " + "、".join(queries)
                bits.append(line)
            elif name == "work" and data.get("count"):
                bits.append(f"读进去 {data['count']} 块")
            elif name == "compile":
                compiled = int(data.get("compiled") or (data.get("raw") or {}).get("compiled") or 0)
                if compiled:
                    bits.append(f"编出 {compiled} 页")
        if bits:
            return (f"第 {key} 轮：" + "；".join(bits))[:180]
    return ""


def _clip(value, limit: int = 120) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _read_json(path, fallback):
    try:
        if not path.exists():
            return fallback
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


def _read_jsonl(path) -> list[dict]:
    try:
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows
    except OSError:
        return []


def current_note() -> str:
    # 对话只读执行流：当前步骤、可行集和续读账本都不能被一句问话改写
    try:
        snapshot = activity.current_snapshot() or {}
        progress = progress_store.peek_progress() or {}
        round_no = progress.get("round") or snapshot.get("round") or 0
        phase = {"BUSY": "还在忙", "SLEEPING": "在歇着", "IDLE": "醒着，没在跑一轮"}
        lines = [f"第 {round_no} 轮，{phase.get(str(progress.get('state') or ''), '状态说不清')}。"]
        if snapshot.get("status") == "running":
            step = next(
                (item for item in reversed(snapshot.get("steps") or []) if item.get("status") == "running"),
                {},
            )
            detail = _clip(step.get("detail"), 120)
            lines.append(f"这一步：{_clip(step.get('name') or progress.get('current_step'), 30)}。{detail}")
        for task in tasks.open_summary(3):
            title = _clip(task.get("title"), 50)
            lines.append(
                f"没读完《{title}》：{int(task.get('chunk_done') or 0)}/{int(task.get('chunk_total') or 0)} 块，{task.get('stage')}。"
            )
        ready = len(tasks.ready_tasks())
        if ready:
            lines.append(f"还有 {ready} 篇读完没整理。")
        state = stats_rules.load_state()
        chunk_chars = int(config.load_diet()["work"]["chunk_chars"])
        lines.append(capacity.evaluate(state, chunk_chars)["summary"])
        personality = state.get("personality") or {}
        lines.append(
            f"性格：好奇 {int(personality.get('curiosity', 50))}，审慎 {int(personality.get('caution', 50))}，"
            f"开放 {int(personality.get('openness', 50))}，固执 {int(personality.get('stubbornness', 50))}。"
        )
        return "\n".join(lines)
    except Exception:
        return ""


RECALL_RE = re.compile(r"以前|之前|上次|旧话|留痕|回看|批注|留言|记得|说过|我叫什么|你刚|那句|那段")
RECALL_STOP = {"以前", "之前", "上次", "记得", "说过", "那句", "那段", "东西", "什么", "名字"}


def _terms(text: str) -> set[str]:
    return {
        word.strip().lower()
        for word in jieba.cut(str(text or ""))
        if len(word.strip()) >= 2 and word.strip() not in VAGUE_WORDS | RECALL_STOP
    }


def chat_recall_note(question: str, reply_to: str = "") -> str:
    if not RECALL_RE.search(question) and not reply_to:
        return ""
    terms = _terms(question + " " + reply_to)
    recent = {str(row.get("content") or "") for row in chat_memory.context()}
    found = []
    rows = chat_memory.read_all()
    if terms:
        for row in rows:
            content = str(row.get("content") or "")
            if content in recent:
                continue
            if any(term in content.lower() for term in terms):
                found.append(row)
    if not found and re.search(r"你刚|那句|接着说|留言", question):
        found = [row for row in reversed(rows) if row.get("role") == "assistant"][:1]
    lines = [
        f"{_clip(row.get('ts'), 25)}，{'他' if row.get('role') == 'user' else '你'}：{_clip(row.get('content'), 140)}"
        for row in found[-4:]
    ]
    return "\n".join(lines)


def trace_note(question: str) -> str:
    if not RECALL_RE.search(question):
        return ""
    records = []
    for row in _read_jsonl(paths.FOLLOWUPS_PATH)[-3:]:
        records.append((str(row.get("ts") or ""), "你主动说", row.get("text"), ""))
    for row in _read_jsonl(paths.VISITS_PATH)[-3:]:
        text = row.get("note") or row.get("thought")
        records.append((str(row.get("ts") or ""), "你回看时想", text, row.get("turn_ts")))
    for row in keeper_notes.read_notes(0)[-3:]:
        records.append((str(row.get("ts") or ""), "他给那段批注", row.get("text"), row.get("turn_ts")))
    for row in _read_jsonl(paths.INVITES_PATH)[-2:]:
        label = "你被叫来留话时说" if row.get("accepted") else "你当时没留话"
        records.append((str(row.get("ts") or ""), label, row.get("text"), row.get("turn_ts")))

    records.sort(key=lambda item: item[0], reverse=True)
    lines = []
    seen = set()
    first_turn = ""
    for ts, label, text, turn_ts in records:
        clean = _clip(text, 140)
        marker = (label, clean, str(turn_ts or ""))
        if not clean or marker in seen:
            continue
        seen.add(marker)
        lines.append(f"{_clip(ts, 25)}，{label}：{clean}")
        if not first_turn and turn_ts:
            first_turn = str(turn_ts)
        if len(lines) >= 5:
            break

    if first_turn:
        rows = chat_memory.read_all()
        for index, row in enumerate(rows):
            if row.get("role") != "user" or str(row.get("ts") or "") != first_turn:
                continue
            segment = []
            for item in rows[index:index + 4]:
                who = "他" if item.get("role") == "user" else "你"
                segment.append(f"{who}：{_clip(item.get('content'), 100)}")
            if segment:
                lines.append("那一段原话：" + "；".join(segment))
            break

    if re.search(r"回看|看了多久|留痕", question):
        looks = _read_jsonl(paths.LOOKS_PATH)
        total_ms = sum(max(0, int(row.get("ms") or 0)) for row in looks)
        lines.append(f"他一共回看了 {len(looks)} 次，停留约 {round(total_ms / 60000, 1)} 分钟。")
    return "\n".join(lines)


def operations_note(question: str) -> str:
    lines = []
    if re.search(r"今天|这几天|日报|多少|学了多少|几轮|成果|收获", question):
        files = sorted(paths.REPORTS_DIR.glob("*.json"))
        data = _read_json(files[-1], {}) if files else {}
        totals = data.get("totals") or {}
        if totals:
            lines.append(
                f"{data.get('date')}：完整跑了 {int(totals.get('rounds') or 0)} 轮，"
                f"觅食 {int(totals.get('foraged_entries') or 0)} 条，留下 {int(totals.get('batch_kept') or 0)} 条，"
                f"新编 {int(totals.get('compiled_pages') or 0)} 页，共有 {int(totals.get('wiki_pages') or 0)} 页。"
            )
    if re.search(r"筛选|候选|批处理|batch|回收", question, re.I):
        ledger = _read_json(paths.BATCH_LEDGER_PATH, {})
        for job in (ledger.get("jobs") or [])[-3:]:
            lines.append(
                f"一次筛选：{_clip(job.get('status'), 20)}，通过 {int(job.get('kept') or 0)} 条，{_clip(job.get('submit_ts'), 25)}。"
            )
    if re.search(r"食谱|吃什么|来源|哪里学|从哪学|抓取源", question):
        from miluan.harvest import channels

        sources = channels.sources()
        names = "、".join(str(item.get("name") or item.get("url") or "") for item in sources if isinstance(item, dict))
        if names:
            lines.append("平时的食谱来源：" + _clip(names, 240))
    if re.search(r"排队|没回|上一句|刚才那句|队列", question):
        data = _read_json(paths.QUEUE_PATH, {})
        messages = data.get("messages") or []
        waiting = sum(1 for row in messages if row.get("status") in {"pending", "processing"})
        lines.append(f"还有 {waiting} 句话没处理完。")
        if messages:
            last = messages[-1]
            lines.append(f"最近一句“{_clip(last.get('content'), 80)}”：{_clip(last.get('status'), 20)}。")
    if re.search(r"里程碑|成就|性格|成长", question):
        reached = _read_json(paths.MILESTONES_PATH, {}).get("reached") or []
        names = "、".join(str(row.get("name") or "") for row in reached if isinstance(row, dict) and row.get("name"))
        if names:
            lines.append("已经到过的成长节点：" + _clip(names, 160))
    if RECALL_RE.search(question):
        memory = _read_json(paths.MEMORY_PATH, None)
        if isinstance(memory, dict) and memory:
            lines.append("更早记下的：" + _clip(json.dumps(memory, ensure_ascii=False), 500))
    return "\n".join(lines)


def interest_note(question: str, pages: list[dict], extra: str = "") -> str:
    try:
        record = curiosity.latest() or {}
    except Exception:
        return ""
    thought = str(record.get("thought") or "").strip()
    if not thought:
        return ""
    probe = question + " " + extra
    touched = (
        thought in probe
        or "想" in question
        or any(thought in (page.get("body") or "") for page in pages)
        or any(thought in str(word) for page in pages for word in page.get("keywords") or [])
    )
    if not touched:
        return ""
    topics = "、".join(
        str(item.get("topic") or "").strip()
        for item in record.get("interests") or []
        if isinstance(item, dict) and item.get("topic")
    )
    return (thought + ("：" + topics if topics else ""))[:80]


def build(
    question: str,
    pages: list[dict],
    history: list[dict] | None = None,
    topic: str = "",
    reply_to: str = "",
) -> list[dict]:
    kind = question_kind(question)
    pivot = kind == "pivot"
    facts = "\n".join(f"- 《{page_title(page)}》：{page_gist(page)}" for page in pages)
    blocks = ["【你记着的】\n" + (facts or "（这一问没有对得上的）")]

    current = current_note()
    if current:
        blocks.append("【你此刻和手头的事】\n" + current)

    doing = doing_note()
    if doing:
        blocks.append("【你最近做过的事】\n" + doing)
    elif kind == "doing":
        blocks.append("【你最近做过的事】\n最近没翻开什么，光在睡。")

    interest = interest_note(question, pages, "" if pivot else " ".join([topic, reply_to]))
    if interest:
        blocks.append("【你最近在琢磨的】（还没弄明白，别下结论）\n" + interest)

    recall = chat_recall_note(question, "" if pivot else reply_to)
    if recall:
        blocks.append("【旧话】\n" + recall)
    traces = trace_note(question)
    if traces:
        blocks.append("【旧话与留痕】\n" + traces)
    operations = operations_note(question)
    if operations:
        blocks.append("【与此问有关的经历】\n" + operations)

    system = "\n\n".join([PERSONA, STYLE_SAMPLES, body_state()["prompt"], GROUND_RULE] + blocks)

    how = INTENT[kind]
    if reply_to and not pivot:
        how += " 他在回【你先说】里的那句原话：先接住那句里的指代和问题，再回他，别当成一个全新的话题。"
    if topic:
        how += f" 他这句是在接你自己提过的「{topic}」，就着这件事说，别当没听见。"
    if not pages:
        if interest:
            how += " 这事你只在琢磨，还没弄懂：说还没弄明白，别替它补一句结论。"
        elif kind in ("what", "why") and not (recall or traces) and not re.search(
            r"你|我|今天|现在|最近|状态|累|饿|留痕|以前|之前", question
        ):
            how += " 这一问你记过的东西里没有，说你没细看过或不知道，别编。"
    how += " 别用“X是/就是……”的句式；答不上来也别绕开他这句。"

    messages = [{"role": "system", "content": system}]
    for item in history or []:
        messages.append({"role": item.get("role", "user"), "content": item["content"]})
    reply_block = f"【你先说】\n{reply_to}\n\n" if reply_to and not pivot else ""
    messages.append(
        {"role": "user", "content": f"{reply_block}【他刚才说】\n{question}\n\n【怎么接】\n{how}"}
    )
    return messages

from __future__ import annotations

from miluan.core import atomic
import json
import logging
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from miluan.core import paths
from miluan.core.progress_store import now_iso

# events.jsonl 是唯一事实，state.json 只是重放出来的投影，重算跑 rebuild_state.py
EVENTS_PATH = paths.EVENTS_PATH
STATE_PATH = paths.STATE_PATH
MILESTONES_PATH = paths.MILESTONES_PATH
STATE_LOCK = paths.lock_path("state")

# 三围可以真正跌到 0，临界态交给 capacity 收窄可行集，不用“最低 10”把它藏起来
STATUS_MIN = 0
VALUE_MAX = 100
# 人格单轮最多动 5，避免一次事件把性格掰弯
PERSONALITY_ROUND_CAP = 5
LOCK_WAIT_SECONDS = 10

INITIAL_STATUS = {"satiety": 60, "fatigue": 20, "focus": 60}
INITIAL_PERSONALITY = {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50}
# 信任：对养育人说的话信几分，0-100；单条回答最多 ±6，攒到 65 才真信
INITIAL_TRUST = 50
TRUST_MAX_DELTA = 6

# 粮仓：觅食找到的东西先存进来，饿了才吃；上限 160 = 两天口粮
PANTRY_INITIAL = 0
PANTRY_CAP = 160
# 每登记 1 条新条目入库 8 份（一条内容顶一顿）；吃 1 份回 1 点饱腹，吃存粮不额外增加疲惫
PANTRY_PER_FORAGE = 8
PANTRY_EAT_THRESHOLD = 55
PANTRY_EAT_TARGET = 85

# 疲惫门控：70 起只吃和睡，85 起只睡，睡到 25 才算缓过来
FATIGUE_REST = 70
# 75 起犯困：人形换困眼，敲三下才会恼
FATIGUE_TIRED = 75
FATIGUE_DEEP = 85
FATIGUE_WAKE = 25

# 情绪：0-100，只喂人形表情和说话语气，不上数值页；跟着事件走，按半衰期自己回落
INITIAL_MOOD = {"joy": 0, "anger": 0, "sorrow": 0, "shy": 0, "surprise": 0}
MOOD_MAX = 100
# 秒：喜/哀/羞是慢变量，怒和惊只留一小会儿
MOOD_HALF_LIFE = {"joy": 2700, "anger": 35, "sorrow": 7200, "shy": 1200, "surprise": 25}

# 事件 → 情绪剂量，和 RULES 分开：三围/人格要上台面，情绪只在后台推表情
MOOD_RULES = {
    "eat": {"joy": 2},
    "feed_like": {"joy": 8, "shy": 4},
    "feed_taste": {"joy": 3},
    "feed_dislike": {"sorrow": 5},
    "feed_refuse": {"sorrow": 4, "anger": 3},
    "answer_believe": {"joy": 6},
    "answer_doubt": {"sorrow": 5},
    "answer_revise_accept": {"joy": 3},
    "answer_revise_resist": {"anger": 4, "surprise": 12},
    "answer_revise_unsure": {"sorrow": 3, "surprise": 8},
    "feedback": {"joy": 5},
    "correct": {"sorrow": 2},
    "batch_result": {"joy": 3},
    "question_ignored": {"sorrow": 9, "anger": 3},
    "visit": {"joy": 4, "shy": 4},
    "followup": {"shy": 2},
    "rest": {"joy": 2},
    "gaze": {"shy": 10},
    # 意外：这些不是“被谁惹到”，是意料之外的一下，所以只加惊
    "door_locked": {"surprise": 18},
    "feed_bad": {"surprise": 15},
}

# 情绪互斥：怒气上来就没心思害羞/高兴，低落时也高兴不起来；直接记负数把存量压下去
MOOD_CONFLICTS = {"anger": {"shy": -40, "joy": -30}, "sorrow": {"joy": -25}}


def _resolve_mood_conflicts(deltas: dict) -> dict:
    """固定额度互斥：写成事件里的负数，重放不会跑偏，也不用读当前状态。"""
    if not deltas:
        return deltas
    out = dict(deltas)
    for key, value in deltas.items():
        if value <= 0:
            continue
        for other, cut in (MOOD_CONFLICTS.get(key) or {}).items():
            out[other] = out.get(other, 0) + cut
    return out

# 醒着：饱腹会掉、专注慢慢回来，疲惫不会自己降；睡着才回疲惫，饱腹掉得慢一半
# 饱腹主要随时间长，不该被“读了多少”吃掉：一天醒 16 小时掉 32、睡 8 小时掉 8，五条内容就补得回来
STATUS_DECAY_AWAKE = {"satiety": -2, "focus": 6}
STATUS_DECAY_SLEEP = {"satiety": -1, "fatigue": -6, "focus": 6}

# 事件类型 → 每单位剂量的变化量；capacity 展示的代价与 record 记账都走 unit_deltas，同一套数
RULES = {
    # 读一块只掉一点饱腹：读书费神不假，但一天读几十块也不该把口粮吃光，饿靠时间慢慢来
    "read": {"status": {"fatigue": 3, "focus": -3, "satiety": -1}},
    # 觅食只把吃的搬进粮仓，不会当场变饱；饿不饿由吃存粮决定
    "forage": {"status": {"fatigue": 1, "focus": -0.3}, "pantry": PANTRY_PER_FORAGE},
    "eat": {"status": {"satiety": 1}, "pantry": -1},
    "filter_submit": {"status": {"fatigue": 1}},
    "compile": {"status": {"fatigue": 3, "focus": -4, "satiety": -1}, "personality": {"openness": 1}},
    "batch_result": {"status": {"focus": 1}, "personality": {"curiosity": 1}},
    "answer": {"status": {"fatigue": 1}, "personality": {"openness": 1}},
    "correct": {"personality": {"caution": 2, "stubbornness": -2}},
    "feedback": {"personality": {"openness": 1, "curiosity": 1}},
    "reflect": {"personality": {"curiosity": 1, "caution": 1}},
    "curiosity": {"personality": {"curiosity": 1}},
    # 她主动问养育人一个自己翻不到的问题：好奇 +1；开口本身耗神，说一句也费点力气
    "question_ask": {"status": {"fatigue": 1, "satiety": -1}, "personality": {"curiosity": 1}},
    # 她只是想跟养育人说一句、听他怎么想（不等他答）：同样算好奇，也一样耗神
    "question_chat": {"status": {"fatigue": 1, "satiety": -1}, "personality": {"curiosity": 1}},
    # 她问过答过也判读完了，养育人晾着几轮不接话也不表态：自动收起，开放 −1、更犹豫，信任另行 −1
    "question_ignored": {"personality": {"openness": -1, "caution": 2}},
    # 养育人明确说不想聊这条：她记着，人更固执，信任另行 −2
    "dismiss_keeper": {"personality": {"stubbornness": 2}},
    # 他不答、只当话题聊过：不算拒绝，好奇 +1
    "dismiss_topic": {"personality": {"curiosity": 1}},
    "visit": {"personality": {"openness": 1}},
    "followup": {"status": {"fatigue": 1}, "personality": {"openness": 1}},
    # 投喂：收下（登记待读）才算进粮仓，尝了好奇 +1；合口/不合口/不碰各动一格人格
    "feed_taste": {"personality": {"curiosity": 1}, "pantry": PANTRY_PER_FORAGE},
    "feed_like": {"personality": {"openness": 1}},
    "feed_dislike": {"personality": {"caution": 1}},
    "feed_refuse": {"personality": {"stubbornness": 1}},
    # 信了她的回答：开放 +1，信任另行叠加；疑了：审慎 +1；半信不加人格
    "answer_believe": {"personality": {"openness": 1}},
    "answer_doubt": {"personality": {"caution": 1}},
    # 更正三态：接受改主意算开放，顶着不改算固执，两说并列算审慎
    "answer_revise_accept": {"personality": {"openness": 1}},
    "answer_revise_resist": {"personality": {"stubbornness": 1}},
    "answer_revise_unsure": {"personality": {"caution": 1}},
    # 睡着被敲门叫醒：睁眼费神，疲惫 +1、专注 −1；醒着连敲三下也走这一格
    "knock": {"status": {"fatigue": 1, "focus": -1}},
    # 主动歇着：只有专注立刻回一点，疲惫仍然只靠睡
    "rest": {"status": {"focus": 6}},
}

MILESTONES = [
    ("好奇心旺盛", "personality", "curiosity", ">=", 80),
    ("固执己见", "personality", "stubbornness", ">=", 80),
    ("饥肠辘辘", "status", "satiety", "<=", 10),
    ("心无旁骛", "status", "focus", ">=", 90),
]

log = logging.getLogger("stats")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _round_half_away(value: float) -> int:
    # round() 遇 .5 往偶数靠，小剂量会被吞成 0；统一离零取整，一点剂量也要在账上留痕
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def _dose_deltas(rates: dict, dose: float) -> dict:
    out = {}
    for key, rate in (rates or {}).items():
        value = _round_half_away(float(rate) * dose)
        if value:
            out[key] = value
    return out


def _pantry_delta(rule: dict, dose: float) -> dict:
    # 粮仓只有一个数，不走状态键名那一套
    value = _round_half_away(float(rule.get("pantry") or 0) * dose)
    return {"pantry": value} if value else {}


def unit_deltas(kind: str) -> dict:
    rule = RULES.get(kind) or {}
    return {
        **_dose_deltas(rule.get("status") or {}, 1.0),
        **_dose_deltas(rule.get("personality") or {}, 1.0),
        **_pantry_delta(rule, 1.0),
    }


def _blank_state() -> dict:
    return {
        "status": dict(INITIAL_STATUS),
        "personality": dict(INITIAL_PERSONALITY),
        "mood": dict(INITIAL_MOOD),
        "trust": INITIAL_TRUST,
        "pantry": PANTRY_INITIAL,
        "updated_ts": None,
        "round": 0,
    }


def _parse_ts(value) -> datetime | None:
    try:
        seen = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return seen if seen.tzinfo else seen.astimezone()


def decay_mood(mood: dict, seconds: float) -> dict:
    """按各自的半衰期把情绪往 0 拉；重放与读取共用同一套数。"""
    elapsed = max(0.0, float(seconds or 0))
    out = {}
    for key, base in INITIAL_MOOD.items():
        try:
            value = float((mood or {}).get(key) or 0)
        except (TypeError, ValueError):
            value = 0.0
        half = float(MOOD_HALF_LIFE.get(key) or 3600)
        out[key] = max(0.0, min(float(MOOD_MAX), value * 0.5 ** (elapsed / half)))
    return out


def _decay_until(state: dict, ts) -> None:
    moment = _parse_ts(ts)
    if moment is None:
        return
    last = _parse_ts(state.get("updated_ts"))
    state["mood"] = decay_mood(state.get("mood") or {}, (moment - last).total_seconds() if last else 0.0)


def mood_of(state: dict) -> dict:
    """读的时候把情绪再衰减到现在，返回整数，别把小数甩到接口上。"""
    now = datetime.now().astimezone()
    last = _parse_ts(state.get("updated_ts"))
    current = decay_mood(state.get("mood") or {}, (now - last).total_seconds() if last else 0.0)
    return {key: int(round(value)) for key, value in current.items()}


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@contextmanager
def _locked():
    lock = FileLock(str(STATE_LOCK), timeout=LOCK_WAIT_SECONDS)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def read_events() -> list[dict]:
    if not EVENTS_PATH.exists():
        return []
    events = []
    for line in EVENTS_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            log.warning("events.jsonl 有一行坏 JSON，跳过")
            continue
        if isinstance(row, dict):
            events.append(row)
    return events


def apply_event(state: dict, event: dict) -> None:
    deltas = event.get("deltas") or {}
    if not isinstance(deltas, dict):
        return
    # 先把情绪衰减到这条事件发生的时刻，再叠这一笔
    _decay_until(state, event.get("ts"))
    for key, raw_delta in deltas.items():
        try:
            delta = int(raw_delta)
        except (TypeError, ValueError):
            continue
        if key in state["status"]:
            state["status"][key] = _clamp(state["status"][key] + delta, STATUS_MIN, VALUE_MAX)
        elif key in state["personality"]:
            state["personality"][key] = _clamp(state["personality"][key] + delta, 0, VALUE_MAX)
        elif key in state["mood"]:
            state["mood"][key] = max(0.0, min(float(MOOD_MAX), float(state["mood"][key]) + delta))
        elif key == "pantry":
            state["pantry"] = _clamp(int(state.get("pantry") or 0) + delta, 0, PANTRY_CAP)
        elif key == "trust":
            state["trust"] = _clamp(int(state.get("trust", INITIAL_TRUST) or 0) + delta, 0, VALUE_MAX)
    try:
        state["round"] = max(int(state.get("round") or 0), int(event.get("round") or 0))
    except (TypeError, ValueError):
        pass
    if event.get("ts"):
        state["updated_ts"] = event["ts"]


def project(events: list[dict]) -> dict:
    state = _blank_state()
    for event in events:
        apply_event(state, event)
    return state


def compute_decay(elapsed_hours: float, sleeping: bool = False) -> dict:
    elapsed = max(0.0, float(elapsed_hours))
    rates = STATUS_DECAY_SLEEP if sleeping else STATUS_DECAY_AWAKE
    deltas = {}
    for key, rate in rates.items():
        value = _round_half_away(rate * elapsed)
        if value:
            deltas[key] = value
    return deltas


def fatigue_gate(state: dict) -> str:
    """ok 正常；rest 只吃和睡；deep 只睡。门控只看疲惫，不看别的。"""
    try:
        fatigue = int((state.get("status") or {}).get("fatigue") or 0)
    except (TypeError, ValueError):
        fatigue = 0
    if fatigue >= FATIGUE_DEEP:
        return "deep"
    if fatigue >= FATIGUE_REST:
        return "rest"
    return "ok"


def pantry_of(state: dict) -> int:
    try:
        return max(0, min(PANTRY_CAP, int(state.get("pantry") or 0)))
    except (TypeError, ValueError):
        return 0


def trust_of(state: dict) -> int:
    """旧 state.json 没有这一格：按初始 50 算，不把缺字段当 0。"""
    try:
        return max(0, min(VALUE_MAX, int(state.get("trust"))))
    except (TypeError, ValueError):
        return INITIAL_TRUST


def _cap_personality(events: list[dict], round_no: int, wanted: dict) -> dict:
    if not wanted:
        return {}
    used = {key: 0 for key in INITIAL_PERSONALITY}
    for event in events:
        try:
            same_round = int(event.get("round") or 0) == round_no
        except (TypeError, ValueError):
            same_round = False
        if not same_round:
            continue
        for key, delta in (event.get("deltas") or {}).items():
            if key in used:
                try:
                    used[key] += int(delta)
                except (TypeError, ValueError):
                    continue

    capped = {}
    for key, delta in wanted.items():
        room_up = PERSONALITY_ROUND_CAP - used.get(key, 0)
        room_down = PERSONALITY_ROUND_CAP + used.get(key, 0)
        value = max(-room_down, min(room_up, int(delta)))
        if value:
            capped[key] = value
    return capped


def _load_milestones() -> dict:
    if not MILESTONES_PATH.exists():
        return {"reached": []}
    try:
        data = json.loads(MILESTONES_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        log.warning("milestones.json 解析失败，按空记录处理")
        return {"reached": []}
    if not isinstance(data, dict) or not isinstance(data.get("reached"), list):
        return {"reached": []}
    return data


def check_milestones(state: dict) -> list[str]:
    data = _load_milestones()
    reached = data["reached"]
    names = {str(item.get("name")) for item in reached if isinstance(item, dict)}
    fresh = []
    for name, layer, key, op, threshold in MILESTONES:
        if name in names:
            continue
        value = (state.get(layer) or {}).get(key, 0)
        hit = value >= threshold if op == ">=" else value <= threshold
        if hit:
            fresh.append(name)
            reached.append({"name": name, "ts": now_iso(), "round": state.get("round", 0)})
    if fresh:
        _write_json_atomic(MILESTONES_PATH, data)
        log.info("达成里程碑：%s", "、".join(fresh))
    return fresh


def _save(state: dict) -> None:
    _write_json_atomic(STATE_PATH, state)
    check_milestones(state)


def _settle_event(events: list[dict], ts: datetime, round_no: int) -> dict | None:
    """把上一条事件到 ts 的自然衰减补成一条账。

    交互事件（敲一下、被看一眼、锁门）也会推进 updated_ts，如果不先补这段衰减，
    睡眠期间该回的疲惫、该掉的饱腹就凭空消失了——敲一次，睡觉时长还要重算一次。
    """
    if not events:
        return None
    last = _parse_ts(events[-1].get("ts"))
    if last is None:
        return None
    elapsed = (ts - last).total_seconds() / 3600
    if elapsed < 0.016:  # 约 1 分钟，连点不刷 0 值事件
        return None
    # 是否按睡着结算：疲惫越过门控线就是睡着，和 nightwatch 的口径一致
    sleeping = fatigue_gate(project(events)) != "ok"
    deltas = compute_decay(elapsed, sleeping)
    if not deltas:
        return None
    return {
        "ts": ts.isoformat(timespec="seconds"),
        "kind": "decay",
        "label": "睡眠衰减" if sleeping else "醒着衰减",
        "round": round_no,
        "elapsed_hours": round(elapsed, 2),
        "sleeping": sleeping,
        "deltas": deltas,
    }


def record(
    kind: str,
    label: str,
    round_no: int,
    *,
    note: str = "",
    ts: str | None = None,
    extra: dict | None = None,
    dose: float = 1.0,
    trust: int = 0,
    mood: dict | None = None,
) -> dict:
    dose = max(0.0, float(dose))
    with _locked():
        events = read_events()
        settle = _settle_event(events, _parse_ts(ts) or datetime.now().astimezone(), round_no)
        if settle:
            events.append(settle)
        rule = RULES.get(kind, {})
        # 情绪按“事件次数”给，不随剂量放大：吃一顿 40 份也只当一次进食
        mood_deltas = {}
        for key, raw in (MOOD_RULES.get(kind) or {}).items():
            value = _round_half_away(float(raw))
            if value and key in INITIAL_MOOD:
                mood_deltas[key] = value
        for key, raw in (mood or {}).items():
            if key not in INITIAL_MOOD:
                continue
            try:
                value = _round_half_away(float(raw))
            except (TypeError, ValueError):
                continue
            if value:
                mood_deltas[key] = mood_deltas.get(key, 0) + value
        mood_deltas = _resolve_mood_conflicts(mood_deltas)
        deltas = {
            **_dose_deltas(rule.get("status") or {}, dose),
            **_cap_personality(events, round_no, _dose_deltas(rule.get("personality") or {}, dose)),
            **_pantry_delta(rule, dose),
            **mood_deltas,
        }
        # 信任是一条单独的账：按判定和个性现算，不走 RULES 的固定剂量
        if int(trust or 0):
            deltas["trust"] = int(trust)
        event = {
            "ts": ts or now_iso(),
            "kind": kind,
            "label": label,
            "round": round_no,
            "deltas": deltas,
        }
        if dose != 1.0:
            event["dose"] = round(dose, 2)
        if note:
            event["note"] = note
        if extra:
            event.update(extra)
        events.append(event)
        with EVENTS_PATH.open("a", encoding="utf-8") as f:
            for row in ([settle] if settle else []) + [event]:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        _save(project(events))
        return event


def record_decay(round_no: int, sleeping: bool = False) -> dict | None:
    with _locked():
        events = read_events()
        current = datetime.now().astimezone()
        last_ts = None
        if events:
            try:
                last_ts = datetime.fromisoformat(str(events[-1].get("ts")))
            except ValueError:
                last_ts = None
        if last_ts is not None and last_ts.tzinfo is None:
            last_ts = last_ts.astimezone()
        elapsed = (current - last_ts).total_seconds() / 3600 if last_ts else 0.0
        deltas = compute_decay(elapsed, sleeping)
        if not deltas:
            return None
        event = {
            "ts": current.isoformat(timespec="seconds"),
            "kind": "decay",
            "label": "睡眠衰减" if sleeping else "醒着衰减",
            "round": round_no,
            "elapsed_hours": round(elapsed, 2),
            "sleeping": bool(sleeping),
            "deltas": deltas,
        }
        events.append(event)
        with EVENTS_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        _save(project(events))
        return event


def auto_eat(round_no: int) -> dict | None:
    """每轮开头：饿了且粮仓有货，就吃到饱。吃存粮不付疲惫。"""
    state = load_state()
    satiety = int((state.get("status") or {}).get("satiety") or 0)
    pantry = pantry_of(state)
    if satiety >= PANTRY_EAT_THRESHOLD or pantry <= 0:
        return None
    amount = min(pantry, max(0, PANTRY_EAT_TARGET - satiety))
    if amount <= 0:
        return None
    return record(
        "eat",
        "吃存粮",
        round_no,
        note=f"吃 {amount} 条，饱腹 {satiety} → {satiety + amount}",
        dose=amount,
    )


def load_state() -> dict:
    with _locked():
        if STATE_PATH.exists():
            try:
                data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("status"), dict):
                    data["pantry"] = pantry_of(data)
                    data["trust"] = trust_of(data)
                    data["mood"] = mood_of(data)
                    return data
                log.warning("state.json 结构不对，按事件重算")
            except json.JSONDecodeError:
                log.warning("state.json 解析失败，按事件重算")
        state = project(read_events())
        state["mood"] = mood_of(state)
        return state


def rebuild() -> dict:
    with _locked():
        state = project(read_events())
        _save(state)
        return state

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from datetime import datetime, timedelta

from miluan.core import activity_history
from miluan.core import capacity
from miluan.core import config
from miluan.core import door
from miluan.core import paths
from miluan.core import progress_store
from miluan.core import stats_rules

POLL_SECONDS = 15
DEFAULT_IDLE_MINUTES = 15
# 没有唤醒间隔表：可行集有事做且上一轮不空转就立刻开下一轮；只想歇着就隔 15 分钟再问
SLEEP_STEP_HOURS = 0.25
SLEEP_STEP_LIMIT = 192
# BUSY 心跳超过这么久、又没子进程，就判为被杀后留下的残影，放行下一轮
STALE_BUSY_SECONDS = 90
# 步骤进行中（如编译要连打几次模型）心跳本来就不刷新，给足时间；超过这个长度还没心跳才是真被杀
STALE_STEP_SECONDS = 600

log = logging.getLogger("nightwatch")

_proc: subprocess.Popen | None = None
_guard = threading.Lock()
_stop = threading.Event()


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        value = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return value if value.tzinfo else value.astimezone()


def today_rounds() -> int:
    today = datetime.now().astimezone().date()
    count = 0
    for record in activity_history.round_records().values():
        started = _parse(record.get("started_ts"))
        if started and started.date() == today:
            count += 1
    return count


def state_now() -> dict:
    """把账本值按“到现在为止”的自然衰减算出来看：只用于显示，不落盘。"""
    return _state_now()


def _state_now() -> dict:
    state = stats_rules.load_state()
    status = {key: int(value) for key, value in (state.get("status") or {}).items()}
    progress = progress_store.peek_progress() or {}
    # 上一轮结束时已经没活可干，或疲惫已过门控线，这段间隔按睡着结算（只有睡着才回疲惫）
    sleeping = bool(progress.get("asleep_after_round")) or stats_rules.fatigue_gate(state) != "ok"
    last = _parse(state.get("updated_ts"))
    if last:
        elapsed = max(0.0, (datetime.now().astimezone() - last).total_seconds() / 3600)
        for key, delta in stats_rules.compute_decay(elapsed, sleeping=sleeping).items():
            if key in status:
                status[key] = max(0, min(100, status[key] + int(delta)))
    return {
        "status": status,
        "personality": dict(state.get("personality") or {}),
        "pantry": stats_rules.pantry_of(state),
        "sleeping": sleeping,
        # 睡醒倒计时的锚点：账本时间 + 当时未取整的疲惫
        "fatigue_anchor": int((state.get("status") or {}).get("fatigue") or 0),
        "updated_ts": state.get("updated_ts"),
    }


def _chunk_chars() -> int:
    try:
        return int((config.load_diet().get("work") or {}).get("chunk_chars", 1500))
    except (TypeError, ValueError):
        return 1500


def _limits(state: dict) -> dict:
    return capacity.evaluate(state, _chunk_chars())["limits"]


def _has_work(limits: dict) -> bool:
    return bool(limits.get("read_chunks") or limits.get("compile_pages") or limits.get("forage_items"))


def _sleep_hours(status: dict, personality: dict) -> float | None:
    """按睡眠衰减往前推，睡到疲惫 ≤25 才算醒；推满两天（192 步）还没到就返回 None。"""
    for step in range(1, SLEEP_STEP_LIMIT + 1):
        hours = step * SLEEP_STEP_HOURS
        later = dict(status)
        for key, rate in stats_rules.STATUS_DECAY_SLEEP.items():
            if key in later:
                later[key] = max(0, min(100, int(status[key] + rate * hours)))
        if int(later.get("fatigue") or 0) <= stats_rules.FATIGUE_WAKE:
            return hours
    return None


def _sleep_seconds_left(fatigue, updated_ts) -> int | None:
    """睡到疲惫 ≤25 的绝对时刻还差多少秒：锚在最后一条事件上，倒计时才会真的往下走。

    旧写法用“从现在起还要睡几个小时”，疲惫是整数、每小时才掉 5 点，于是 12 分钟内这个
    时长一动不动，轮询又把目标往后推，前端就永远停在同一个数上。
    """
    last = _parse(updated_ts)
    if last is None:
        return None
    try:
        value = int(fatigue or 0)
    except (TypeError, ValueError):
        value = 0
    if value <= stats_rules.FATIGUE_WAKE:
        return 0
    rate = abs(float(stats_rules.STATUS_DECAY_SLEEP.get("fatigue") or 5))
    wake_at = last + timedelta(hours=(value - stats_rules.FATIGUE_WAKE) / rate)
    return max(0, int((wake_at - datetime.now().astimezone()).total_seconds()))


def _last_round() -> dict:
    records = activity_history.round_records()
    return records[max(records)] if records else {}


def _worked(record: dict) -> bool:
    for step in record.get("steps") or []:
        if step.get("status") != "done":
            continue
        data = step.get("data") or {}
        name = step.get("name")
        if name in ("work", "forage") and int(data.get("count") or 0) > 0:
            return True
        if name == "compile" and int((data.get("raw") or {}).get("compiled") or 0) > 0:
            return True
    return False


def _idle_seconds(idle_minutes: int) -> int:
    record = _last_round()
    if not record or _worked(record):
        return 0
    started = _parse(record.get("started_ts")) or _parse(record.get("ended_ts"))
    if not started:
        return 0
    due = started + timedelta(minutes=idle_minutes)
    return max(0, int((due - datetime.now().astimezone()).total_seconds()))


def snapshot() -> dict:
    wake = config.load_diet()["wake"]
    idle_minutes = int(wake.get("idle_retry_minutes", DEFAULT_IDLE_MINUTES))
    state = state_now()
    limits = _limits(state)
    gate = stats_rules.fatigue_gate({"status": state["status"]})
    # 门禁只管“出门”：锁上后觅食额度不算活，也不许应急出门，屋里读书编译照排
    door_locked = door.locked()
    if door_locked:
        limits = {**limits, "forage_items": 0}
    # 门控线以上不算“有活”：那点觅食额度是应急用的，不能拿来排正常班
    has_work = gate == "ok" and _has_work(limits)
    # 70–84 只吃和睡：饿了且粮仓有货，就醒一次把饭吃了再接着睡
    wants_food = (
        gate == "rest"
        and int(state["status"].get("satiety") or 0) < stats_rules.PANTRY_EAT_THRESHOLD
        and state["pantry"] > 0
    )
    progress = progress_store.peek_progress() or {}
    # 饱腹和粮仓都见底：允许在同一场觉里应急出门一次，抓完继续睡
    emergency = (
        gate != "ok"
        and not door_locked
        and int(state["status"].get("satiety") or 0) <= 0
        and state["pantry"] <= 0
        and bool(progress.get("last_wake_ts"))
        and progress.get("emergency_round_ts") != progress.get("last_wake_ts")
    )
    busy = progress.get("state") == progress_store.BUSY and not _stale_busy(progress)
    child_alive = running()
    now = datetime.now().astimezone()

    if has_work:
        seconds_left = _idle_seconds(idle_minutes)
    elif wants_food or emergency:
        seconds_left = 0
    else:
        # 睡着时用绝对锚点算剩余秒数；没有 updated_ts 的旧账才退回“还要睡几小时”
        anchored = _sleep_seconds_left(state.get("fatigue_anchor"), state.get("updated_ts"))
        if anchored is not None:
            seconds_left = anchored
        else:
            hours = _sleep_hours(state["status"], state["personality"])
            seconds_left = int(hours * 3600) if hours else SLEEP_STEP_LIMIT * int(SLEEP_STEP_HOURS * 3600)

    return {
        "auto": bool(wake.get("auto", True)),
        "door_locked": door_locked,
        "idle_retry_minutes": idle_minutes,
        "last_wake_ts": progress.get("last_wake_ts"),
        "next_wake_ts": (now + timedelta(seconds=seconds_left)).isoformat(timespec="seconds"),
        "seconds_left": seconds_left,
        "today_rounds": today_rounds(),
        "has_work": has_work,
        "wants_food": wants_food,
        "emergency": emergency,
        "gate": gate,
        "pantry": state["pantry"],
        "sleeping": state["sleeping"],
        "busy": busy,
        "running": busy or child_alive,
        "can_run": (not busy)
        and (not child_alive)
        and (has_work or wants_food or emergency)
        and seconds_left <= 0,
    }


def running() -> bool:
    with _guard:
        return _proc is not None and _proc.poll() is None


def _stale_busy(progress: dict, alive: bool = False) -> bool:
    """BUSY 但没子进程、心跳也停了：上一轮被强杀留下的残影。
    只看心跳，不看 current_step：进程在步骤中途被杀时游标会留在文件里，
    若因为“有当前步骤”就认定她还活着，她会永远停在这一轮，连手动推进都起不来。
    正在跑的步骤期间心跳不刷新，所以步骤中给更长的判死时间。"""
    if progress.get("state") != progress_store.BUSY:
        return False
    if alive:
        return False
    beat = _parse(progress.get("updated_ts"))
    if beat is None:
        return True
    limit = STALE_STEP_SECONDS if progress.get("current_step") else STALE_BUSY_SECONDS
    return (datetime.now().astimezone() - beat).total_seconds() > limit


def spawn(dry_run: bool = False) -> dict:
    # 只起子进程，绝不在这里直接调 run_round：长时间任务会占着接口进程，锁和日志都会乱
    global _proc
    with _guard:
        if _proc is not None and _proc.poll() is None:
            return {"started": False, "reason": "上一轮还没跑完"}
        progress = progress_store.peek_progress() or {}
        # 残影 BUSY 放行：info 判断为被杀残留时不该拦 spawn（run_round 拿到锁后会自己改判 IDLE）
        if progress.get("state") == progress_store.BUSY and not _stale_busy(progress):
            return {"started": False, "reason": "执行流正忙"}
        args = [sys.executable, "-m", "miluan.pipeline.run_once"]
        if dry_run:
            args.append("--dry-run")
        try:
            _proc = subprocess.Popen(
                args,
                cwd=str(paths.ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            log.error("起子进程失败：%s", exc)
            return {"started": False, "reason": str(exc)}
        return {"started": True, "pid": _proc.pid, "dry_run": dry_run}


def _release_stale_busy() -> bool:
    """被杀轮次留下的 BUSY：只有拿得到整轮锁（说明真没人在跑）才改判沉睡。
    不改判的话，状态页会一直停在「正在跑这一轮」，下一轮也排不出来。"""
    progress = progress_store.peek_progress() or {}
    if not _stale_busy(progress):
        return False
    try:
        with progress_store.hold_progress() as live:
            if live.get("state") != progress_store.BUSY:
                return False
            live["state"] = progress_store.SLEEPING
            live["current_step"] = None
            live["step_started_ts"] = None
            return True
    except progress_store.ProgressBusy:
        # 锁还在别人手里：说明这一轮真的还在跑，别动
        return False


def tick() -> None:
    """守夜的一跳：先看快照再决定起不起。wake.auto 关掉就是“只手动推进”，
    不能再凭 can_run 自己开轮；手动 /api/run 仍直接走 spawn。"""
    if _release_stale_busy():
        log.warning("上一轮是被强杀留下的 BUSY，已改判沉睡")
    snap = snapshot()
    if not snap.get("auto") or not snap.get("can_run"):
        return
    result = spawn()
    if result.get("started"):
        log.info("守夜到点，自动开一轮：pid=%s", result["pid"])


def _loop() -> None:
    while not _stop.wait(POLL_SECONDS):
        try:
            tick()
        except Exception:
            log.exception("守夜调度出错，下一跳再试")


def start() -> None:
    if any(thread.name == "nightwatch" for thread in threading.enumerate()):
        return
    threading.Thread(target=_loop, name="nightwatch", daemon=True).start()
    log.info("守夜已启动")

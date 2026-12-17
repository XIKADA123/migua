from __future__ import annotations

from miluan.core import atomic

import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv
from filelock import FileLock

from miluan.core import paths

log = logging.getLogger("llm_pool")

ENV_PATH = paths.ROOT / ".env"
STATE_PATH = paths.KEYS_STATE_PATH
STATE_LOCK = paths.lock_path("keys_state")
KEY_ENV_PREFIX = "MILUAN_LLM_KEY_"
# 接口地址和模型名只从本机读：优先 .env / 环境变量，其次仓库外的可选网关配置文件
CONFIG_PATH = Path(os.environ.get("MILUAN_LLM_CONFIG") or (Path.home() / ".miluan" / "gateway.json"))

# 免费档每个 key 并发上限 1，把 N 个 key 当 N 条车道轮询、按错误码冷却；key 原文只在 .env 和内存里
load_dotenv(ENV_PATH, override=False)


def _gateway_config() -> dict:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        log.warning("模型网关配置读取失败，按未配置处理")
        return {}
    return raw if isinstance(raw, dict) else {}


_CONFIG = _gateway_config()
BASE_URL = (os.environ.get("MILUAN_LLM_BASE_URL") or str(_CONFIG.get("base_url") or "")).rstrip("/")
MODEL = os.environ.get("MILUAN_LLM_CHAT_MODEL") or str(_CONFIG.get("chat_model") or "")
BATCH_MODEL = os.environ.get("MILUAN_LLM_BATCH_MODEL") or str(_CONFIG.get("batch_model") or MODEL)
BATCH_ENDPOINT = os.environ.get("MILUAN_LLM_BATCH_ENDPOINT") or str(_CONFIG.get("batch_endpoint") or "/chat/completions")

WAIT_SECONDS = 10.0
LOCK_WAIT_SECONDS = 5.0
POLL_SECONDS = 0.25
REQUEST_TIMEOUT_SECONDS = 30
SHORT_COOLDOWN_SECONDS = 5
# 429 限流按分钟回补额度，5 秒后重试必然再撞墙，给足一分钟再回来
RATE_LIMIT_COOLDOWN_SECONDS = 60
RATE_LIMIT_CODES = {"1302", "1305"}
DAY_COOLDOWN_CODES = {
    "1113",
    "1304",
    "1308",
    "1309",
    "1310",
    "1311",
    "1312",
    "1313",
    "1314",
}

BUSY_REPLY = "我现在有点忙不过来，过一会儿再问我吧。"
MOCK_REPLY = "（dry-run）我听见了，这一轮不真的调用模型。"

_cursor = 0
# in_flight 是跨进程占用标记，进程被杀没人释放，超过这个时长当租约过期自动收回
IN_FLIGHT_LEASE_SECONDS = 180


def load_keys() -> dict[str, str]:
    load_dotenv(ENV_PATH, override=False)
    found = {}
    for name, value in os.environ.items():
        if not name.startswith(KEY_ENV_PREFIX):
            continue
        suffix = name[len(KEY_ENV_PREFIX) :]
        if not suffix.isdigit() or not value.strip():
            continue
        found[int(suffix)] = value.strip()
    return {f"key_{index}": found[index] for index in sorted(found)}


def mask_key(key: str) -> str:
    return key[:2] + "***" if len(key) <= 10 else f"{key[:6]}****{key[-4:]}"


def seconds_until_midnight() -> float:
    now = datetime.now()
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1.0, (tomorrow - now).total_seconds())


class KeyFailed(RuntimeError):
    def __init__(self, reason: str, cooldown_seconds: float):
        super().__init__(reason)
        self.reason = reason
        self.cooldown_seconds = cooldown_seconds


def _read_state(keys: dict[str, str]) -> dict:
    raw = {}
    if STATE_PATH.exists():
        try:
            raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("keys_state.json 解析失败，按空状态重建")
            raw = {}
    slots = raw.get("slots") if isinstance(raw, dict) else None
    if not isinstance(slots, dict):
        slots = {}
    clean = {}
    for alias in keys:
        slot = slots.get(alias)
        clean[alias] = slot if isinstance(slot, dict) else {"in_flight": False, "cooldown_until": None, "fail_count": 0}
        clean[alias].setdefault("in_flight", False)
        clean[alias].setdefault("cooldown_until", None)
        clean[alias].setdefault("fail_count", 0)
        since = clean[alias].get("in_flight_ts")
        if clean[alias]["in_flight"]:
            expired = not isinstance(since, (int, float)) or time.time() - since > IN_FLIGHT_LEASE_SECONDS
            if expired:
                clean[alias]["in_flight"] = False
                clean[alias]["in_flight_ts"] = None
                log.warning("回收过期占用：%s", alias)
    return {"slots": clean}


def _write_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(STATE_PATH.parent), prefix=".keys-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, STATE_PATH)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


# FileLock 只保证跨进程互斥，同进程多线程会同时读到同一个空闲 key，得再套一道线程锁
_STATE_THREAD_LOCK = threading.RLock()


@contextmanager
def _state_locked(keys: dict[str, str]):
    with _STATE_THREAD_LOCK:
        lock = FileLock(str(STATE_LOCK), timeout=LOCK_WAIT_SECONDS)
        lock.acquire()
        try:
            state = _read_state(keys)
            yield state
            _write_state(state)
        finally:
            lock.release()


def _acquire(keys: dict[str, str], deadline: float) -> str | None:
    global _cursor
    aliases = list(keys)
    while time.monotonic() < deadline:
        now = time.time()
        with _state_locked(keys) as state:
            slots = state["slots"]
            for offset in range(len(aliases)):
                alias = aliases[(_cursor + offset) % len(aliases)]
                slot = slots[alias]
                if slot["in_flight"]:
                    continue
                cooldown = slot["cooldown_until"]
                if cooldown and cooldown > now:
                    continue
                slot["in_flight"] = True
                slot["in_flight_ts"] = now
                slot["cooldown_until"] = None
                _cursor = (_cursor + offset + 1) % len(aliases)
                log.info("取到 %s（%s）", alias, mask_key(keys[alias]))
                return alias
        time.sleep(POLL_SECONDS)
    return None


def _release(keys: dict[str, str], alias: str) -> None:
    with _state_locked(keys) as state:
        slot = state["slots"].get(alias)
        if slot:
            slot["in_flight"] = False
            slot["in_flight_ts"] = None


def _penalize(keys: dict[str, str], alias: str, cooldown_seconds: float) -> None:
    with _state_locked(keys) as state:
        slot = state["slots"][alias]
        slot["in_flight"] = False
        slot["in_flight_ts"] = None
        slot["cooldown_until"] = time.time() + cooldown_seconds
        slot["fail_count"] = int(slot.get("fail_count", 0)) + 1


def _response_error_code(response) -> str | None:
    try:
        data = response.json()
    except Exception:
        return None
    if isinstance(data, dict):
        inner = data.get("error", data)
        if isinstance(inner, dict) and inner.get("code") is not None:
            return str(inner["code"])
    return None


def _error_code(exc: Exception) -> str | None:
    response = getattr(exc, "response", None)
    if response is None:
        return None
    return _response_error_code(response)


def _cooldown_for(code: str | None) -> float:
    if code in RATE_LIMIT_CODES:
        return RATE_LIMIT_COOLDOWN_SECONDS
    if code in DAY_COOLDOWN_CODES:
        return seconds_until_midnight()
    return SHORT_COOLDOWN_SECONDS


def _call_key(key: str, messages: list[dict], temperature: float, retry_on_timeout: bool) -> str:
    # 不经过厂商 SDK，直接按通用对话补全格式发请求；重试一直由这里的凭据池统一管
    if not BASE_URL or not MODEL:
        raise KeyFailed("模型网关未配置", SHORT_COOLDOWN_SECONDS)
    try:
        response = requests.post(
            f"{BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": MODEL, "messages": messages, "temperature": temperature},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        if retry_on_timeout:
            log.warning("网络异常，同 key 再试一次")
            return _call_key(key, messages, temperature, retry_on_timeout=False)
        raise KeyFailed("网络连续异常", SHORT_COOLDOWN_SECONDS) from exc
    if response.status_code >= 400:
        code = _response_error_code(response)
        raise KeyFailed(f"接口错误码 {code or response.status_code}", _cooldown_for(code))
    try:
        payload = response.json()
        return (payload["choices"][0]["message"]["content"] or "").strip()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise KeyFailed("返回结构异常", SHORT_COOLDOWN_SECONDS) from exc


def chat(messages: list[dict], *, dry_run: bool = False, temperature: float = 0.6) -> str:
    if dry_run:
        log.info("dry-run：返回 mock，不碰凭据池")
        return MOCK_REPLY

    keys = load_keys()
    if not keys:
        log.error("没有配置 %s*，返回固定话术", KEY_ENV_PREFIX)
        return BUSY_REPLY

    max_attempts = max(2, len(keys) * 2)
    for _ in range(max_attempts):
        alias = _acquire(keys, time.monotonic() + WAIT_SECONDS)
        if alias is None:
            break
        try:
            text = _call_key(keys[alias], messages, temperature, retry_on_timeout=True)
        except KeyFailed as failure:
            _penalize(keys, alias, failure.cooldown_seconds)
            log.warning(
                "%s 失败（%s），冷却 %s 秒后换道",
                alias,
                failure.reason,
                int(failure.cooldown_seconds),
            )
            continue
        _release(keys, alias)
        return text

    log.warning("凭据池没有可用 key，返回固定话术")
    return BUSY_REPLY


def lease_key(wait_seconds: float = WAIT_SECONDS) -> tuple[str, str] | None:
    keys = load_keys()
    if not keys:
        return None
    deadline = time.monotonic() + wait_seconds
    alias = _acquire(keys, deadline)
    if alias is None:
        return None
    return alias, keys[alias]


def lease_key_for(alias: str, wait_seconds: float = 5.0) -> tuple[str, str] | None:
    # Batch 的 poll/download 必须用提交该 job 的同账号 key，跨账号查不到对方 job
    keys = load_keys()
    if alias not in keys:
        return None
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        now = time.time()
        with _state_locked(keys) as state:
            slot = state["slots"].get(alias)
            if slot and not slot["in_flight"]:
                cd = slot.get("cooldown_until")
                if not cd or cd <= now:
                    slot["in_flight"] = True
                    slot["cooldown_until"] = None
                    return alias, keys[alias]
        time.sleep(POLL_SECONDS)
    return None


def release_key(alias: str) -> None:
    keys = load_keys()
    if alias in keys:
        _release(keys, alias)


def cool_down_key(alias: str, cooldown_seconds: float = SHORT_COOLDOWN_SECONDS) -> None:
    keys = load_keys()
    if alias in keys:
        _penalize(keys, alias, cooldown_seconds)


def key_status() -> list[dict]:
    keys = load_keys()
    if not keys:
        return []
    with _state_locked(keys) as state:
        now = time.time()
        rows = []
        for alias, slot in state["slots"].items():
            cooldown = slot.get("cooldown_until")
            rows.append(
                {
                    "alias": alias,
                    "masked": mask_key(keys[alias]),
                    "in_flight": bool(slot.get("in_flight")),
                    "cooldown_left": max(0, int(cooldown - now)) if cooldown else 0,
                    "fail_count": int(slot.get("fail_count", 0)),
                }
            )
        return rows

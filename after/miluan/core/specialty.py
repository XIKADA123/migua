from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from miluan.core import atomic
from miluan.core import paths

# 自我学习的两个相：
# 全相 = 默认，各域都看；定相 = 养育人亲手给她定下的专向，只往代码 / AI / 计算机里钻。
# 开关只改之后的主动探索与觅食筛选，旧 wiki、旧认知账本和旧念头一律原地不动。
DEFAULT_NAME = "全相"
NAME = "定相"
DOMAIN = "代码 · AI · 计算机"
DESCRIPTION = "自定专向：代码 · AI · 计算机"
SPECIALTY_PATH = paths.SPECIALTY_PATH
SPECIALTY_LOCK = paths.lock_path("specialty")
LOCK_WAIT_SECONDS = 5

# 命中的词只用于筛掉跑题内容，不要求模型逐字照抄；宁宽勿严，避免把正经技术词挡在外面
_CJK_PATTERN = (
    r"代码|编程|程序|算法|数据结构|软件|开发|前端|后端|全栈|接口|数据库|"
    r"操作系统|计算机网络|计算机|人工智能|机器学习|深度学习|神经网络|"
    r"大模型|模型|语言模型|自然语言|计算机视觉|算力|芯片|云原生|容器|微服务|"
    r"架构|编译|调试|测试|运维|开源|版本控制|工程化|提示词|智能体|"
    r"向量|检索|推理|训练|部署|脚本|框架|组件|浏览器|客户端|服务端|自动化|"
    r"产品经理|数据科学|数据分析|信息安全|网络安全"
)
_ASCII_PATTERN = (
    r"AI|AIGC|AGI|LLM|NLP|CV|RAG|Agent|Prompt|Transformer|"
    r"GPU|CPU|API|SDK|Git|Linux|Docker|Kubernetes|"
    r"Python|Java|JavaScript|TypeScript|Rust|Golang|Go|C\+\+|SQL|NoSQL|Redis|MySQL|"
    r"Web|HTTP|JSON|Vue|React|Node|OpenAI|ChatGPT|GPT|Claude|Copilot|Cursor|MCP"
)
_TOPIC_RE = re.compile(
    rf"(?:{_CJK_PATTERN})|(?<![A-Za-z0-9])(?:{_ASCII_PATTERN})(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# 模型不可用时兜底的专向起点；旧关键词里已有沾边的会优先排前面
SEED_KEYWORDS = (
    "大模型 Agent 工具调用",
    "向量数据库 检索",
    "Python 异步编程",
    "Transformer 注意力机制",
    "RAG 检索增强生成",
    "Linux 性能排查",
    "数据结构 算法",
    "Git 版本控制",
)

log = logging.getLogger("specialty")


def _load() -> dict:
    if not SPECIALTY_PATH.exists():
        return {}
    try:
        data = json.loads(SPECIALTY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("specialty.json 读不了，按全相处理")
        return {}
    return data if isinstance(data, dict) else {}


def active() -> bool:
    return bool(_load().get("active"))


def snapshot() -> dict:
    on = active()
    return {
        "active": on,
        "word": NAME if on else DEFAULT_NAME,
        "all_word": DEFAULT_NAME,
        "special_word": NAME,
        "domain": DOMAIN,
        "description": DESCRIPTION,
    }


def set_active(value: bool) -> dict:
    payload = {
        "active": bool(value),
        "word": NAME if value else DEFAULT_NAME,
        "updated_ts": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    SPECIALTY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(SPECIALTY_LOCK), timeout=LOCK_WAIT_SECONDS):
        fd, tmp_path = tempfile.mkstemp(dir=str(SPECIALTY_PATH.parent), prefix=".specialty-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            atomic.replace(tmp_path, SPECIALTY_PATH)
        finally:
            if Path(tmp_path).exists():
                Path(tmp_path).unlink()
    log.info("自设专向：%s", NAME if value else DEFAULT_NAME)
    return snapshot()


def matches(text: str) -> bool:
    return bool(_TOPIC_RE.search(str(text or "")))


def filter_keywords(words: list[str]) -> list[str]:
    """从现有词里挑出沾代码 / AI / 计算机的，保持原顺序去重。"""
    picked: list[str] = []
    for word in words or []:
        text = str(word or "").strip()
        if text and matches(text) and text not in picked:
            picked.append(text)
    return picked


def seed_keywords(existing: list[str] | None = None) -> list[str]:
    """定相兜底词：先沿用旧词里沾边的，再补上领域起点，保证不会跑回泛域。"""
    picked = filter_keywords(existing or [])
    for word in SEED_KEYWORDS:
        if word not in picked:
            picked.append(word)
    return picked


def prompt_hint() -> str:
    return (
        "你现在处在养育人给你定下的自设专向「定相」里："
        f"自我学习只朝 {DOMAIN} 走。"
        "兴趣必须落在代码、编程、算法、软件工程、前后端与系统、数据库、网络与操作系统、"
        "人工智能、大模型、机器学习、AI 应用与工具链这些方向里；"
        "thought 也围绕这个方向说，不要提生活、娱乐、文旅、情感这类无关话题。"
        "query 仍按原来的要求给能直接检索的关键词。"
    )

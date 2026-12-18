from __future__ import annotations

import logging
from pathlib import Path

import yaml

from miluan.core import paths

# 觅食渠道只留在本地：抓取源和检索口都不进仓库，换机器自己照 channels.example.yaml 填一份
CHANNELS_PATH = paths.ROOT / "channels.local.yaml"
EXAMPLE_PATH = paths.ROOT / "channels.example.yaml"

log = logging.getLogger("channels")


def _read() -> dict:
    target = Path(CHANNELS_PATH)
    if not target.exists():
        return {}
    try:
        data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        log.warning("channels.local.yaml 读不出来：%s，这一轮当她手上没有渠道", exc)
        return {}
    if not isinstance(data, dict):
        log.warning("channels.local.yaml 顶层必须是键值结构，按空处理")
        return {}
    return data


def sources() -> list[dict]:
    """她平时翻的那几个源；没填就是空手，不拿示例文件顶上。"""
    out = []
    for item in _read().get("sources") or []:
        if not isinstance(item, dict):
            log.warning("抓取源不是键值结构，跳过：%r", item)
            continue
        url = str(item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            log.warning("抓取源地址不合法，跳过：%r", url)
            continue
        out.append({"name": str(item.get("name") or url).strip(), "url": url})
    return out


def search(name: str) -> str:
    """检索口：hn / wiki_zh / wiki_en / so；没配就返回空串，调用方跳过这一口。"""
    value = str((_read().get("search") or {}).get(name) or "").strip()
    if not value.startswith(("http://", "https://")):
        return ""
    return value


def link(name: str) -> str:
    """条目链接模板（带 {id}）：代码里不写任何站名，没配就返回空串，调用方跳过这一条。"""
    value = str((_read().get("links") or {}).get(name) or "").strip()
    return value if value.startswith(("http://", "https://")) else ""

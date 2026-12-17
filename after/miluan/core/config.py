from __future__ import annotations

import logging
from pathlib import Path

import yaml

from miluan.core import paths

DIET_PATH = paths.ROOT / "diet.yaml"

DEFAULTS = {
    "character": {"name": "麋鸹", "tone_default": "平常"},
    "wake": {"idle_retry_minutes": 15, "auto": True},
    "forage": {
        "shallow_max_items": 10,
        "medium_max_items": 20,
        "deep_max_items": 40,
        "request_timeout_seconds": 20,
        "sources": [],
    },
    "filter": {
        "score_threshold": 6,
        "max_llm_calls_per_run": 20,
        "skip_keywords": [],
    },
    "work": {"read_chunks_per_wake": 3, "chunk_chars": 1500},
    "compile": {"min_confidence": 0.5, "max_tasks_per_run": 3, "max_workers": 3},
    "curiosity": {"enabled": True, "max_queries": 3, "results_per_query": 4},
}

log = logging.getLogger("diet")


def load_diet(path: Path | None = None) -> dict:
    target = Path(path) if path else DIET_PATH
    if not target.exists():
        raise FileNotFoundError(f"找不到食性配置：{target}")
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{target} 顶层必须是键值结构")
    return _merge_defaults(raw)


def _merge_defaults(raw: dict) -> dict:
    merged = {}
    for section, defaults in DEFAULTS.items():
        user_section = raw.get(section) or {}
        if not isinstance(user_section, dict):
            log.warning("%s 不是键值结构，整段用默认值", section)
            user_section = {}
        picked = {}
        for key, default in defaults.items():
            value = user_section.get(key, default)
            if not _same_shape(value, default):
                log.warning("%s.%s 类型不对，回退默认值 %r", section, key, default)
                value = default
            picked[key] = value
        merged[section] = picked
        unknown = set(user_section) - set(defaults)
        if unknown:
            log.warning("%s 有未识别字段：%s，本轮忽略", section, ", ".join(sorted(unknown)))
    unknown_sections = set(raw) - set(DEFAULTS)
    if unknown_sections:
        log.warning("diet.yaml 有未识别段落：%s", ", ".join(sorted(unknown_sections)))
    return merged


def _same_shape(value, default) -> bool:
    # bool 是 int 的子类，不单独挡一下会把 true 当成 1 收下
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, type(default))

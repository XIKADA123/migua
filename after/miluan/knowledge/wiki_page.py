from __future__ import annotations

from miluan.core import atomic

import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

import yaml

# frontmatter 固定五项：source_links / confidence / last_updated / related / search_keywords
MAX_RELATED = 6

log = logging.getLogger("wiki_page")


def read_frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        meta = yaml.safe_load(parts[1])
    except yaml.YAMLError:
        log.warning("frontmatter 解析失败：%s", path.name)
        return {}
    return meta if isinstance(meta, dict) else {}


def render_frontmatter(meta: dict) -> str:
    dumped = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{dumped}\n---\n\n"


def render_items(payload: dict) -> str:
    lines = []
    if payload["entities"]:
        lines.append("### 实体")
        lines.extend(f"- {item}" for item in payload["entities"])
        lines.append("")
    if payload["relations"]:
        lines.append("### 关系")
        lines.extend(f"- {a} —{rel}→ {b}" for a, rel, b in payload["relations"])
        lines.append("")
    lines.append("### 断言")
    lines.extend(f"- {item}" for item in payload["assertions"])
    lines.append("")
    return "\n".join(lines)


def render_section(entry: dict, payload: dict, now: str) -> str:
    return f"## 追加 {now[:10]}\n\n{render_items(payload)}### 来源\n- {entry['link']}\n"


def render_new_page(entry: dict, payload: dict, now: str) -> str:
    meta = {
        "source_links": [entry["link"]],
        "confidence": payload["confidence"],
        "last_updated": now,
        "related": payload["related"],
        "search_keywords": payload["search_keywords"],
    }
    title = str(entry.get("title") or payload["slug"])
    return f"{render_frontmatter(meta)}# {title}\n\n{render_items(payload)}### 来源\n- {entry['link']}\n"


def strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    parts = text.split("---", 2)
    return parts[2].lstrip("\n") if len(parts) == 3 else text


def merge_meta(old: dict, new: dict) -> dict:
    def as_list(value) -> list[str]:
        if isinstance(value, str):
            return [value]
        return [str(item) for item in value] if isinstance(value, list) else []

    links = list(dict.fromkeys([*as_list(old.get("source_links")), *new["source_links"]]))
    related = list(dict.fromkeys([*as_list(old.get("related")), *new["related"]]))[:MAX_RELATED]
    keywords = list(dict.fromkeys([*as_list(old.get("search_keywords")), *new["search_keywords"]]))[:12]
    try:
        old_conf = float(old.get("confidence") or 0)
    except (TypeError, ValueError):
        old_conf = 0.0
    return {
        "source_links": links,
        "confidence": max(old_conf, new["confidence"]),
        "last_updated": new["last_updated"],
        "related": related,
        "search_keywords": keywords,
    }


def retarget_link(old_link: str, new_link: str, wiki_dir: Path) -> int:
    """她改口认了新说法：把页里挂的旧来源换成新来源，改口那枚按钮才不会指回废条。"""
    old = str(old_link or "").strip()
    new = str(new_link or "").strip()
    if not old or not new or old == new or not wiki_dir.exists():
        return 0
    changed = 0
    for path in wiki_dir.glob("*.md"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if old not in text:
            continue
        fd, tmp_path = tempfile.mkstemp(dir=str(wiki_dir), prefix=f".{path.stem}-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text.replace(old, new))
                f.flush()
                os.fsync(f.fileno())
            atomic.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        changed += 1
    return changed


def write_page(entry: dict, payload: dict, wiki_dir: Path) -> Path:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    wiki_dir.mkdir(exist_ok=True)
    path = wiki_dir / f"{payload['slug']}.md"
    new_meta = {
        "source_links": [entry["link"]],
        "confidence": payload["confidence"],
        "last_updated": now,
        "related": payload["related"],
        "search_keywords": payload["search_keywords"],
    }

    if path.exists():
        # 同 slug 只合并元数据，正文一直往后追加，不做语义合并也不裁冲突
        meta = merge_meta(read_frontmatter(path), new_meta)
        old_body = strip_frontmatter(path.read_text(encoding="utf-8")).rstrip()
        text = f"{render_frontmatter(meta)}{old_body}\n\n{render_section(entry, payload, now)}"
    else:
        text = render_new_page(entry, payload, now)

    fd, tmp_path = tempfile.mkstemp(dir=str(wiki_dir), prefix=f".{payload['slug']}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return path

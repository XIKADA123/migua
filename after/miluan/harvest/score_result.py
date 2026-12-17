from __future__ import annotations

from miluan.core import atomic

import json
import logging
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

SCORE_MIN = 0
SCORE_MAX = 10
# scored 记录要能追溯：分数、理由、当时阈值、作业号一起落盘
REASON_CHARS = 40

log = logging.getLogger("score")


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            log.warning("跳过一行坏 JSON：%s", path.name)
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def make_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]


def parse_score(text: str) -> tuple[int | None, str]:
    cleaned = re.sub(r"```(?:json)?", "", text or "").replace("```", "").strip()
    data = None
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if match:
            try:
                data = json.loads(match.group(0))
            except json.JSONDecodeError:
                data = None
    if not isinstance(data, dict):
        return None, ""
    try:
        score = int(round(float(data.get("score"))))
    except (TypeError, ValueError):
        return None, ""
    reason = str(data.get("reason") or "").strip()[:REASON_CHARS]
    return max(SCORE_MIN, min(SCORE_MAX, score)), reason


def parse_results(path: Path) -> dict[str, tuple[int, str]]:
    scores = {}
    for row in read_jsonl(path):
        custom_id = row.get("custom_id")
        body = (row.get("response") or {}).get("body") or {}
        choices = body.get("choices") or []
        if not custom_id or not choices:
            continue
        content = (choices[0].get("message") or {}).get("content") or ""
        score, reason = parse_score(content)
        if score is not None:
            scores[custom_id] = (score, reason)
    return scores


def score_results(
    result_path: Path,
    candidates_path: Path,
    job: dict,
    threshold: int,
    result_ts: str,
    out_dir: Path,
) -> tuple[int, Path | None]:
    scores = parse_results(result_path)
    candidates = {row.get("custom_id"): row for row in read_jsonl(candidates_path)}
    rows = []
    kept = 0
    for custom_id, (score, reason) in scores.items():
        entry = candidates.get(custom_id)
        if entry is None:
            continue
        is_kept = score >= threshold
        rows.append(
            {
                **entry,
                "score": score,
                "reason": reason,
                "kept": is_kept,
                "threshold": threshold,
                "batch_job_id": job["job_id"],
                "submit_ts": job.get("submit_ts"),
                "result_ts": result_ts,
            }
        )
        kept += 1 if is_kept else 0
    if not rows:
        return 0, None
    path = out_dir / f"scored_{make_stamp()}.jsonl"
    write_jsonl(path, rows)
    return kept, path

from __future__ import annotations

import logging
from pathlib import Path

from miluan.llm import batch_api
from miluan.llm import llm_pool
from miluan.core.progress_store import now_iso
from miluan.harvest.score_result import make_stamp, read_jsonl, score_results, write_jsonl

from miluan.core import paths

BATCH_DIR = paths.BATCH_DIR

SUMMARY_CHARS = 800
FAILED_STATUSES = {"failed", "expired", "cancelled"}
# 送过批且没失败的 job，其候选不再重复送；失败的留着下一轮重试
SUBMITTED_STATUSES = {"submitted", "done"}

SYSTEM_PROMPT = (
    "你是麋鸹的筛选器。给候选文章打 0 到 10 分，判断它是否值得进入知识库："
    "信息密度高、有具体事实或方法的给高分；营销稿、标题党、重复观点给低分。"
    '只输出 JSON：{"score": 整数, "reason": "讲了什么，好在哪或差在哪"}，不要其他文字；'
    "reason 不超过 20 字，写具体判断，别写字数要求本身。"
)

log = logging.getLogger("filter")


def seen_links() -> set[str]:
    # 只排掉打过分的，会让“送过但没回结果”的那批每轮重新出现，候选数看着一直很大，其实全是旧货
    links = set()
    for path in sorted(BATCH_DIR.glob("scored_*.jsonl")):
        for row in read_jsonl(path):
            link = str(row.get("link") or "").strip()
            if link:
                links.add(link)
    for job in batch_api.read_ledger().get("jobs") or []:
        if job.get("status") not in SUBMITTED_STATUSES:
            continue
        path = Path(str(job.get("candidates_path") or ""))
        if not path.exists():
            continue
        for row in read_jsonl(path):
            link = str(row.get("link") or "").strip()
            if link:
                links.add(link)
    return links


def collect_candidates() -> list[dict]:
    links = seen_links()
    candidates = []
    for path in sorted(BATCH_DIR.glob("raw_*.jsonl")):
        for row in read_jsonl(path):
            link = str(row.get("link") or "").strip()
            if not link or link in links:
                continue
            links.add(link)
            candidates.append(row)
    return candidates


def drop_by_keywords(entries: list[dict], keywords: list[str]) -> tuple[list[dict], int]:
    words = [str(word).strip().casefold() for word in keywords if str(word).strip()]
    if not words:
        return entries, 0
    kept = []
    for entry in entries:
        text = f"{entry.get('title', '')} {entry.get('summary', '')}".casefold()
        if any(word in text for word in words):
            continue
        kept.append(entry)
    return kept, len(entries) - len(kept)


def read_curiosity() -> int:
    # 属性引擎单独维护 state.json，这里只借它的加锁读，不裸读文件
    try:
        from miluan.core import stats_rules

        personality = stats_rules.load_state().get("personality") or {}
        return max(0, min(100, int(personality.get("curiosity", 50))))
    except Exception:
        log.warning("好奇读取失败，按 50 算")
        return 50


def threshold_for(diet: dict) -> int:
    base = int(diet["filter"]["score_threshold"])
    # 阈值随好奇浮动：好奇每偏离中线 20 点，阈值挪 1 分，最多 ±2
    shift = round((50 - read_curiosity()) / 20)
    return max(0, min(10, base + shift))


def build_request(custom_id: str, entry: dict) -> dict:
    user = "\n".join(
        [
            f"标题：{entry.get('title', '')}",
            f"来源：{entry.get('source', '')}",
            f"摘要：{str(entry.get('summary', ''))[:SUMMARY_CHARS]}",
        ]
    )
    return {
        "custom_id": custom_id,
        "method": "POST",
        "url": batch_api.BATCH_ENDPOINT,
        "body": {
            "model": llm_pool.BATCH_MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
            "temperature": 0.1,
            "max_tokens": 80,
        },
    }


def write_batch_files(entries: list[dict], stamp: str) -> tuple[Path, Path]:
    requests = []
    sidecar = []
    for index, entry in enumerate(entries, start=1):
        custom_id = f"item-{index:04d}"
        requests.append(build_request(custom_id, entry))
        sidecar.append({"custom_id": custom_id, **entry})
    request_path = BATCH_DIR / f"requests_{stamp}.jsonl"
    candidates_path = BATCH_DIR / f"candidates_{stamp}.jsonl"
    write_jsonl(request_path, requests)
    write_jsonl(candidates_path, sidecar)
    return request_path, candidates_path


def run_filter(diet: dict, dry_run: bool = False) -> dict:
    candidates = collect_candidates()
    filtered, skipped = drop_by_keywords(candidates, diet["filter"].get("skip_keywords") or [])
    cap = int(diet["filter"]["max_llm_calls_per_run"])
    batch_entries = filtered[:cap]
    summary = {
        "candidates": len(candidates),
        "skipped": skipped,
        "capped": len(batch_entries),
        "curiosity": read_curiosity(),
        "threshold": threshold_for(diet),
    }
    if not batch_entries:
        return summary

    if dry_run:
        summary["mock"] = f"{len(batch_entries)} 条走 mock 打分，不写文件"
        return summary

    pending = batch_api.pending_jobs()
    if pending:
        summary["blocked"] = f"{len(pending)} 个未完成 job，先等结果"
        return summary
    if not llm_pool.load_keys():
        summary["error"] = "没有可用 key，无法提交 Batch"
        return summary

    stamp = make_stamp()
    request_path, candidates_path = write_batch_files(batch_entries, stamp)
    record = batch_api.submit(request_path, candidates_path, len(batch_entries))
    if record is None:
        detail = getattr(batch_api, "LAST_ERROR", None)
        summary["error"] = f"Batch 提交失败：{detail}" if detail else "Batch 提交失败"
        return summary
    summary["job_id"] = record["job_id"]
    return summary


def fetch_pending(diet: dict, dry_run: bool = False) -> dict:
    pending = batch_api.pending_jobs()
    result = {"pending": len(pending), "done": 0, "failed": 0, "kept": 0, "jobs": []}
    if not pending:
        return result
    if dry_run:
        log.info("dry-run：%d 个未完成 job 不拉取", len(pending))
        return result

    threshold = threshold_for(diet)
    for job in pending:
        remote = batch_api.poll(job)
        if remote is None:
            continue
        status = remote.get("status")
        if status in FAILED_STATUSES:
            batch_api.mark_job(job["job_id"], status="failed", result_ts=now_iso())
            result["failed"] += 1
            continue
        if status != "completed":
            continue
        output_file_id = remote.get("output_file_id")
        if not output_file_id:
            batch_api.mark_job(job["job_id"], status="failed", result_ts=now_iso())
            result["failed"] += 1
            continue
        result_path = batch_api.download_result(job, output_file_id)
        if result_path is None:
            continue
        result_ts = now_iso()
        kept, scored_path = score_results(
            result_path,
            Path(job["candidates_path"]),
            job,
            threshold,
            result_ts,
            BATCH_DIR,
        )
        batch_api.mark_job(
            job["job_id"],
            status="done",
            result_path=str(result_path),
            scored_path=str(scored_path) if scored_path else None,
            result_ts=result_ts,
        )
        result["done"] += 1
        result["kept"] += kept
        result["jobs"].append(
            {
                "job_id": job["job_id"],
                "submit_ts": job.get("submit_ts"),
                "kept": kept,
                "result_ts": result_ts,
            }
        )
    return result

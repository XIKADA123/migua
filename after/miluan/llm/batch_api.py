from __future__ import annotations

from miluan.core import atomic

import json
import logging
import os
import tempfile
from pathlib import Path

import requests
from filelock import FileLock

from miluan.llm import llm_pool
from miluan.core import paths
from miluan.core.progress_store import now_iso

BATCH_DIR = paths.BATCH_DIR
LEDGER_PATH = paths.BATCH_LEDGER_PATH
LEDGER_LOCK = paths.lock_path("batch_jobs")

BATCH_ENDPOINT = llm_pool.BATCH_ENDPOINT
# 台账单独一把 batch_jobs.lock，不和 progress/queue/state 的锁顺序混在一起
REQUEST_TIMEOUT_SECONDS = 60
LOCK_WAIT_SECONDS = 10

log = logging.getLogger("batch")
LAST_ERROR: str | None = None


class BatchError(RuntimeError):
    pass


def read_ledger() -> dict:
    if not LEDGER_PATH.exists():
        return {"jobs": []}
    try:
        data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        log.error("batch_jobs.json 解析失败，按空台账处理")
        return {"jobs": []}
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        log.error("batch_jobs.json 结构不对，按空台账处理")
        return {"jobs": []}
    return data


def _write_ledger(data: dict) -> None:
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(LEDGER_PATH.parent), prefix=".batch-jobs-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, LEDGER_PATH)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _append_job(record: dict) -> None:
    with FileLock(str(LEDGER_LOCK), timeout=LOCK_WAIT_SECONDS):
        data = read_ledger()
        data["jobs"].append(record)
        _write_ledger(data)


def mark_job(job_id: str, **fields) -> None:
    with FileLock(str(LEDGER_LOCK), timeout=LOCK_WAIT_SECONDS):
        data = read_ledger()
        for job in data["jobs"]:
            if job.get("job_id") == job_id:
                job.update(fields)
                break
        _write_ledger(data)


def pending_jobs() -> list[dict]:
    return [job for job in read_ledger()["jobs"] if job.get("status") == "submitted"]


def _auth_headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _http_error(response: requests.Response) -> RuntimeError:
    error = RuntimeError(f"接口错误 {response.status_code}")
    error.response = response
    return error


def _post(key: str, path: str, *, json_body: dict | None = None, files=None, data=None):
    # 每个 key 单独发请求：凭据只放在这一次的请求头里，租约归还后不串用
    if not llm_pool.BASE_URL:
        raise BatchError("模型网关未配置")
    response = requests.post(
        f"{llm_pool.BASE_URL}{path}",
        headers=_auth_headers(key),
        json=json_body,
        files=files,
        data=data,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code >= 400:
        raise _http_error(response)
    return response


def _get(key: str, path: str):
    if not llm_pool.BASE_URL:
        raise BatchError("模型网关未配置")
    response = requests.get(
        f"{llm_pool.BASE_URL}{path}",
        headers=_auth_headers(key),
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code >= 400:
        raise _http_error(response)
    return response


def _error_text(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            data = response.json()
        except Exception:
            data = None
        if isinstance(data, dict):
            inner = data.get("error", data)
            if isinstance(inner, dict):
                code = inner.get("code")
                message = inner.get("message")
                if code or message:
                    return f"错误码 {code or '?'}：{message or ''}".strip(" ：")
        return f"接口错误 {response.status_code}"
    if isinstance(exc, requests.RequestException):
        return "网络异常"
    return str(exc)


def _lease_for_job(job: dict) -> tuple[str, str] | None:
    alias = job.get("key_alias")
    if alias:
        leased = llm_pool.lease_key_for(alias)
        if leased is not None:
            return leased
    return llm_pool.lease_key()


def submit(request_path: Path, candidates_path: Path, count: int, dry_run: bool = False) -> dict | None:
    if dry_run:
        log.info("dry-run：%d 条请求不提交", count)
        return None

    leased = llm_pool.lease_key()
    if leased is None:
        log.warning("没有可用 key，Batch 不提交")
        return None
    alias, key = leased
    try:
        with request_path.open("rb") as handle:
            uploaded = _post(
                key,
                "/files",
                files={"file": (request_path.name, handle, "application/jsonl")},
                data={"purpose": "batch"},
            ).json()
        input_file_id = uploaded.get("id")
        if not input_file_id:
            raise BatchError("上传没返回 file_id")

        batch = _post(
            key,
            "/batches",
            json_body={
                "input_file_id": input_file_id,
                "endpoint": BATCH_ENDPOINT,
                "auto_delete_input_file": True,
                "metadata": {"project": "miluan-filter", "count": str(count)},
            },
        ).json()
        job_id = batch.get("id")
        if not job_id:
            raise BatchError("建 job 没返回 id")
    except Exception as exc:
        global LAST_ERROR
        LAST_ERROR = _error_text(exc)
        llm_pool.cool_down_key(alias, llm_pool.SHORT_COOLDOWN_SECONDS)
        log.error("Batch 提交失败：%s", LAST_ERROR)
        return None
    finally:
        llm_pool.release_key(alias)

    record = {
        "job_id": job_id,
        "submit_ts": now_iso(),
        "status": "submitted",
        "remote_status": batch.get("status"),
        "result_path": None,
        "request_path": str(request_path),
        "candidates_path": str(candidates_path),
        "input_file_id": input_file_id,
        "count": count,
        "key_alias": alias,
    }
    _append_job(record)
    log.info("Batch 已提交：%s，%d 条", job_id, count)
    return record


def poll(job: dict) -> dict | None:
    leased = _lease_for_job(job)
    if leased is None:
        log.warning("没有可用 key，跳过轮询 %s", job.get("job_id"))
        return None
    alias, key = leased
    try:
        remote = _get(key, f"/batches/{job['job_id']}").json()
    except Exception as exc:
        llm_pool.cool_down_key(alias, llm_pool.SHORT_COOLDOWN_SECONDS)
        log.warning("轮询 %s 失败：%s", job.get("job_id"), _error_text(exc))
        return None
    finally:
        llm_pool.release_key(alias)

    mark_job(job["job_id"], remote_status=remote.get("status"), last_poll_ts=now_iso())
    return {
        "id": remote.get("id"),
        "status": remote.get("status"),
        "output_file_id": remote.get("output_file_id"),
        "error_file_id": remote.get("error_file_id"),
    }


def download_result(job: dict, output_file_id: str) -> Path | None:
    leased = _lease_for_job(job)
    if leased is None:
        log.warning("没有可用 key，结果下载不了")
        return None
    alias, key = leased
    try:
        raw = _get(key, f"/files/{output_file_id}/content").content
    except Exception as exc:
        llm_pool.cool_down_key(alias, llm_pool.SHORT_COOLDOWN_SECONDS)
        log.error("下载结果失败：%s", _error_text(exc))
        return None
    finally:
        llm_pool.release_key(alias)

    BATCH_DIR.mkdir(exist_ok=True)
    target = BATCH_DIR / f"results_{job['job_id']}.jsonl"
    _write_bytes_atomic(target, raw)
    log.info("结果已保存：%s", target.name)
    return target


def _write_bytes_atomic(target: Path, raw: bytes) -> None:
    fd, tmp_path = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        atomic.replace(tmp_path, target)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

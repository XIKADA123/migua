from __future__ import annotations

import io
import json
import logging
import zipfile

from filelock import FileLock, Timeout

from miluan.core import paths
from miluan.core import progress_store
from miluan.core import stats_rules

# 只打白名单：业务数据和配置，.env、Batch 原始请求与结果不进包
LOCK_WAIT_SECONDS = 5

RAW_FILES = (
    paths.EVENTS_PATH,
    paths.DECISIONS_PATH,
    paths.BATCH_LEDGER_PATH,
    paths.MILESTONES_PATH,
    paths.KEYS_STATE_PATH,
    paths.ROOT / "diet.yaml",
)
FOLDERS = (paths.REPORTS_DIR, paths.WIKI_DIR, paths.LOGS_DIR)

log = logging.getLogger("export")


def _queue_snapshot() -> dict:
    try:
        with FileLock(str(paths.lock_path("queue")), timeout=LOCK_WAIT_SECONDS):
            if not paths.QUEUE_PATH.exists():
                return {"messages": [], "dead_letter": []}
            try:
                data = json.loads(paths.QUEUE_PATH.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                log.warning("queue.json 解析失败，导出空队列")
                return {"messages": [], "dead_letter": []}
            return data if isinstance(data, dict) else {"messages": [], "dead_letter": []}
    except Timeout:
        return {"messages": [], "dead_letter": [], "warning": "queue.lock 被占用"}


def build_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(
            "state.json",
            json.dumps(stats_rules.load_state(), ensure_ascii=False, indent=2),
        )
        progress = progress_store.peek_progress()
        if progress is not None:
            bundle.writestr("progress.json", json.dumps(progress, ensure_ascii=False, indent=2))
        bundle.writestr("queue.json", json.dumps(_queue_snapshot(), ensure_ascii=False, indent=2))

        for path in RAW_FILES:
            if path.exists():
                bundle.write(path, arcname=path.name)
        for folder in FOLDERS:
            if not folder.exists():
                continue
            for path in sorted(folder.glob("*")):
                if path.is_file():
                    bundle.write(path, arcname=f"{folder.name}/{path.name}")
    return buffer.getvalue()

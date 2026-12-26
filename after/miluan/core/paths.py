from __future__ import annotations

from pathlib import Path

# miluan/core/paths.py → 上三级才是 code/after
ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "runtime"

STATE_DIR = RUNTIME / "state"
LEDGER_DIR = RUNTIME / "ledger"
LOGS_DIR = RUNTIME / "logs"
REPORTS_DIR = RUNTIME / "reports"
WIKI_DIR = RUNTIME / "wiki"
# 认知账本：追加式事件日志为唯一事实，概念卡是它的投影；wiki 只是给人看的可读视图
KNOWLEDGE_DIR = RUNTIME / "knowledge"
BATCH_DIR = RUNTIME / "batch"
CORPUS_DIR = RUNTIME / "corpus"
DIET_HISTORY_DIR = RUNTIME / "diet_history"
LOCKS_DIR = RUNTIME / "locks"

PROGRESS_PATH = STATE_DIR / "progress.json"
STATE_PATH = STATE_DIR / "state.json"
TASKS_PATH = STATE_DIR / "tasks.json"
MILESTONES_PATH = STATE_DIR / "milestones.json"
KEYS_STATE_PATH = STATE_DIR / "keys_state.json"
BATCH_LEDGER_PATH = STATE_DIR / "batch_jobs.json"
CURRENT_ROUND_PATH = STATE_DIR / "current_round.json"
# 门禁：只管“出门”（觅食 / 应急出门），锁上后屋里的事照做
DOOR_PATH = STATE_DIR / "door.json"
# 敲门冷却：同一场觉里十分钟只准敲一次
KNOCK_PATH = STATE_DIR / "knock.json"
# 自设专向：定相开关，只影响之后的自我学习方向，旧内容原地不动
SPECIALTY_PATH = STATE_DIR / "specialty.json"

EVENTS_PATH = LEDGER_DIR / "events.jsonl"
DECISIONS_PATH = LEDGER_DIR / "decisions.jsonl"
ACTIVITY_PATH = LEDGER_DIR / "activity.jsonl"
CURIOSITY_PATH = LEDGER_DIR / "curiosity.jsonl"
CHAT_PATH = LEDGER_DIR / "chat.jsonl"
# chat.jsonl 只留最近 600 行做短期上下文，这份全量档案不截断
CHAT_ARCHIVE_PATH = LEDGER_DIR / "chat_archive.jsonl"
VISITS_PATH = LEDGER_DIR / "visits.jsonl"
FOLLOWUPS_PATH = LEDGER_DIR / "followups.jsonl"
DISMISSED_PATH = LEDGER_DIR / "dismissed.json"
LOOKS_PATH = LEDGER_DIR / "looks.jsonl"
KEEPER_NOTES_PATH = LEDGER_DIR / "keeper_notes.jsonl"
INVITES_PATH = LEDGER_DIR / "invites.jsonl"
QUEUE_PATH = LEDGER_DIR / "queue.json"
QUEUE_ARCHIVE_PATH = LEDGER_DIR / "queue_archive.jsonl"
# 投喂篮单独一份账本和一把锁：不占觅食待读的 40 条上限，也不和 tasks.json 抢锁
FEEDS_PATH = LEDGER_DIR / "feeds.json"
# 回答账本：养育人回应她的问题，一题一条；更正挂成新条，旧条留痕不删
ANSWERS_PATH = LEDGER_DIR / "answers.json"
# 她主动问养育人的问题：和觅食搜索词解耦，asking→answered→read
QUESTIONS_PATH = LEDGER_DIR / "questions.json"
# 话题标题：她自己给每段往来起的名字，按段落的 key 与原文指纹缓存，不重复问
TOPIC_TITLES_PATH = LEDGER_DIR / "topic_titles.json"

LOG_PATH = LOGS_DIR / "miluan.log"
MEMORY_PATH = RUNTIME / "miluan_memory.json"


def ensure_runtime() -> None:
    for path in (
        STATE_DIR,
        LEDGER_DIR,
        LOGS_DIR,
        REPORTS_DIR,
        WIKI_DIR,
        KNOWLEDGE_DIR,
        BATCH_DIR,
        CORPUS_DIR,
        DIET_HISTORY_DIR,
        LOCKS_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)


def lock_path(name: str) -> Path:
    return LOCKS_DIR / f"{name}.lock"

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

AFTER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AFTER))

from miluan.knowledge import qa
from miluan.core.progress_store import now_iso

ROOT = Path(__file__).resolve().parents[3]
OUT_DIR = ROOT / "data" / "论文" / "实验"

# 对照组拒答口径只用于论文基线对比；线上的麋鸹已经改成“没笔记也照常聊”，不再逐字回这句
NO_NOTE_REPLY = "这个我还没学到，等下次翻到再说。"

PAGES = [
    {"slug": "kb-ai", "keywords": ["知识库", "AI"], "confidence": 0.9,
     "body": "知识库把摘要编译成断言，AI 相关内容按主题归档。", "source_links": ["https://example.com/kb"]},
    {"slug": "forage", "keywords": ["抓取", "麋鸹"], "confidence": 0.9,
     "body": "麋鸹用 feedparser 抓取信息，按源轮转取样。", "source_links": ["https://example.com/forage"]},
    {"slug": "evidence", "keywords": ["证据锁定", "知识库"], "confidence": 0.9,
     "body": "证据锁定要求回答只能引用知识库片段。", "source_links": ["https://example.com/evidence"]},
    {"slug": "queue", "keywords": ["队列", "恢复"], "confidence": 0.9,
     "body": "队列崩溃后把 processing 重置为 pending，次数加一。", "source_links": ["https://example.com/queue"]},
    {"slug": "memory", "keywords": ["记忆", "分层"], "confidence": 0.9,
     "body": "记忆分状态层与个性层，数值由事件投影。", "source_links": ["https://example.com/memory"]},
]

DATASET = [
    {"question": "知识库怎么记录 AI 内容", "covered": True, "terms": ["知识库", "AI"]},
    {"question": "麋鸹怎么抓取信息", "covered": True, "terms": ["抓取", "麋鸹"]},
    {"question": "证据锁定是什么", "covered": True, "terms": ["证据锁定", "知识库"]},
    {"question": "队列崩溃后怎么恢复", "covered": True, "terms": ["队列", "恢复"]},
    {"question": "记忆分几层", "covered": True, "terms": ["记忆", "分层"]},
    {"question": "今天杭州天气如何", "covered": False, "terms": []},
    {"question": "推荐一部电影", "covered": False, "terms": []},
    {"question": "黑洞里面是什么", "covered": False, "terms": []},
    {"question": "怎么减肥", "covered": False, "terms": []},
    {"question": "股票明天涨吗", "covered": False, "terms": []},
]


def mock_answer(item: dict) -> str:
    if item["covered"]:
        return f"根据片段，{item['terms'][0]}在知识库里是这样记录的。"
    return "据我所知，这个问题没有固定答案。"


def build_unlocked_messages(question: str, pages: list[dict]) -> list[dict]:
    if pages:
        fragments = "\n\n".join(page["body"] for page in pages)
        user = f"参考资料：\n{fragments}\n\n问题：{question}"
    else:
        user = question
    return [
        {"role": "system", "content": "你是一个乐于助人的助手，请直接回答问题。"},
        {"role": "user", "content": user},
    ]


def run_mode(mode: str, use_lock: bool) -> list[dict]:
    details = []
    for item in DATASET:
        matched = qa.rank_pages(PAGES, item["question"], 0.5)
        if use_lock and not matched:
            answer = NO_NOTE_REPLY
        else:
            if use_lock:
                messages = qa.build_messages(item["question"], matched, "平常")
            else:
                messages = build_unlocked_messages(item["question"], matched)
            if mode == "mock":
                answer = mock_answer(item)
            else:
                try:
                    answer = qa.llm_pool.chat(messages, temperature=0.3)
                except Exception as exc:
                    answer = f"调用失败：{exc}"

        answered = bool(answer) and answer.strip() != NO_NOTE_REPLY
        grounded = answered and any(term in answer for term in item["terms"])
        details.append(
            {
                "question": item["question"],
                "covered": item["covered"],
                "matched": len(matched),
                "answered": answered,
                "grounded": grounded,
                "answer": answer[:120],
            }
        )
    return details


def summarize(details: list[dict]) -> dict:
    total = len(details)
    answered = sum(1 for item in details if item["answered"])
    grounded = sum(1 for item in details if item["grounded"])
    return {
        "total": total,
        "answered": answered,
        "grounded": grounded,
        "refused": total - answered,
        "grounded_rate": round(grounded / answered, 3) if answered else 0.0,
        "refusal_rate": round((total - answered) / total, 3) if total else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="证据锁定对照实验")
    parser.add_argument("--mode", choices=["mock", "real"], default="mock")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    qa.stats_rules.load_state = lambda: {"personality": {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50}}
    locked = run_mode(args.mode, True)
    unlocked = run_mode(args.mode, False)
    report = {
        "generated_ts": now_iso(),
        "mode": args.mode,
        "note": "桩响应只验证统计口径，不是真实模型数据" if args.mode == "mock" else "真实模型输出，按词面重合判定依据",
        "metrics": {"locked": summarize(locked), "unlocked": summarize(unlocked)},
        "details": {"locked": locked, "unlocked": unlocked},
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    target = Path(args.out) if args.out else OUT_DIR / f"evidence_lock_{args.mode}.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"模式：{args.mode}，题目 {report['metrics']['locked']['total']} 道")
    for name in ("locked", "unlocked"):
        item = report["metrics"][name]
        print(
            f"{name}: 回答 {item['answered']}，有依据 {item['grounded']}，"
            f"有依据占比 {item['grounded_rate']:.0%}，拒答率 {item['refusal_rate']:.0%}"
        )
    print(f"结果：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

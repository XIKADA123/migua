from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AFTER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AFTER))

# 回答账本 / 敲门 / 门禁附言 / 篮子撤回：路径全指到临时目录，模型和聊天流都打桩
from miluan.core import door
from miluan.core import paths
from miluan.core import stats_rules
from miluan.knowledge import answers
from miluan.knowledge import chat_memory
from miluan.knowledge import feeds
from miluan.knowledge import knock
from miluan.knowledge import questions
from miluan.knowledge import wiki_compile
from miluan.pipeline import run_once


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        answers.ANSWERS_PATH = self.tmp / "answers.json"
        answers.ANSWERS_LOCK = self.tmp / "answers.lock"
        answers.MEMORY_PATH = self.tmp / "miluan_memory.json"
        answers.MEMORY_LOCK = self.tmp / "memory.lock"
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"
        door.DOOR_PATH = self.tmp / "door.json"
        door.DOOR_LOCK = self.tmp / "door.lock"
        knock.KNOCK_PATH = self.tmp / "knock.json"
        knock.KNOCK_LOCK = self.tmp / "knock.lock"
        questions.QUESTIONS_PATH = self.tmp / "questions.json"
        questions.QUESTIONS_LOCK = self.tmp / "questions.lock"
        feeds.FEEDS_PATH = self.tmp / "feeds.json"
        feeds.FEEDS_LOCK = self.tmp / "feeds.lock"
        paths.CHAT_PATH = self.tmp / "chat.jsonl"
        paths.CHAT_ARCHIVE_PATH = self.tmp / "chat_archive.jsonl"
        chat_memory.CHAT_LOCK = self.tmp / "chat.lock"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _state(self, trust: int = 50, **personality) -> dict:
        data = {
            "status": {"satiety": 60, "fatigue": 20, "focus": 60},
            "personality": {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50, **personality},
            "trust": trust,
            "pantry": 0,
            "round": 0,
            "updated_ts": None,
        }
        stats_rules.STATE_PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data


class AnswerLedgerTests(_Base):
    def test_add_dedupes_and_caps(self):
        first = answers.add("向量检索", "怎么找近邻", "先建索引再搜")
        self.assertTrue(first["ok"])
        self.assertEqual(first["answer"]["status"], answers.STATUS_PENDING)

        again = answers.add("向量检索", "怎么找近邻", "换个说法")
        self.assertFalse(again["ok"])
        self.assertIn("答过了", again["error"])

        self.assertFalse(answers.add("", "", "")["ok"])
        self.assertFalse(answers.add("话题", "", "回答")["ok"])
        self.assertFalse(answers.add("话题", "问题", "")["ok"])

    def test_pending_is_capped(self):
        for index in range(answers.MAX_PENDING):
            self.assertTrue(answers.add("话题", f"问题{index}", "答一句")["ok"])
        overflow = answers.add("话题", "问题溢出", "答一句")
        self.assertFalse(overflow["ok"])
        self.assertIn("没被她读到", overflow["error"])

    def test_withdraw_only_pending(self):
        record = answers.add("话题", "问题", "答一句")["answer"]
        self.assertTrue(answers.withdraw(record["id"])["ok"])
        self.assertEqual(answers.get(record["id"])["status"], answers.STATUS_WITHDRAWN)
        # 撤回后这题可以重答
        self.assertTrue(answers.add("话题", "问题", "重答一句")["ok"])

        kept = answers.add("话题", "另一题", "答一句")["answer"]
        answers.mark(kept["id"], answers.STATUS_READ)
        result = answers.withdraw(kept["id"])
        self.assertFalse(result["ok"])
        self.assertIn("读过了", result["error"])

    def test_revise_needs_read_and_one_pending(self):
        record = answers.add("话题", "问题", "旧说法")["answer"]
        self.assertFalse(answers.revise(record["id"], "新说法")["ok"])

        answers.mark(record["id"], answers.STATUS_READ)
        self.assertTrue(answers.revise(record["id"], "新说法")["ok"])
        second = answers.revise(record["id"], "又改一次")
        self.assertFalse(second["ok"])
        self.assertIn("还没看", second["error"])

    def test_land_splits_by_length(self):
        short = answers.add("话题", "问题", "短" * answers.LAND_CHARS)["answer"]
        self.assertEqual(answers.land(short, 1), "memory")
        long = answers.add("话题", "长题", "长" * (answers.LAND_CHARS + 1))["answer"]
        self.assertEqual(answers.land(long, 1), "compile_backlog")

        data = json.loads(answers.MEMORY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(data["facts"]), 1)
        self.assertEqual(data["facts"][0]["source"], "据养育人说")
        self.assertEqual(len(data["compile_backlog"]), 1)

    def test_trust_delta_and_belief(self):
        self.assertEqual(answers.trust_delta("strong", {"openness": 50, "stubbornness": 50}), 6)
        self.assertEqual(answers.trust_delta("absurd", {"openness": 50, "stubbornness": 50}), -3)
        # 开放高、固执低：加分仍然封顶 +6
        self.assertEqual(answers.trust_delta("strong", {"openness": 90, "stubbornness": 10}), 6)
        # 固执高：加分变少
        self.assertLess(answers.trust_delta("strong", {"openness": 20, "stubbornness": 90}), 5)
        self.assertEqual(answers.belief_of(65), "believe")
        self.assertEqual(answers.belief_of(64), "unsure")
        self.assertEqual(answers.belief_of(35), "doubt")
        self.assertEqual(answers.belief_of(36), "unsure")


class AnswerStepTests(_Base):
    def test_believe_lands_short_answer(self):
        record = answers.add("向量检索", "怎么找近邻", "先建索引再搜")["answer"]
        self._state(trust=60)
        said = []
        with mock.patch.object(answers, "judge_answer", return_value={"verdict": "strong", "reply": "记下了。"}), \
                mock.patch.object(run_once.chat_memory, "append", side_effect=lambda role, text: said.append(text)):
            result = run_once.step_answer({}, False, {}, 1)

        saved = answers.get(record["id"])
        self.assertEqual(saved["status"], answers.STATUS_READ)
        self.assertEqual(saved["belief"], "believe")
        self.assertEqual(saved["landed"], "memory")
        self.assertEqual(saved["trust_delta"], 6)
        self.assertEqual(said, ["记下了。"])
        self.assertEqual(result["count"], 1)

        event = stats_rules.read_events()[-1]
        self.assertEqual(event["kind"], "answer_believe")
        self.assertEqual(event["deltas"]["trust"], 6)

    def test_unsure_only_traces(self):
        record = answers.add("话题", "问题", "答一句")["answer"]
        self._state(trust=50)
        with mock.patch.object(answers, "judge_answer", return_value={"verdict": "weak", "reply": "听着像猜的"}), \
                mock.patch.object(run_once.chat_memory, "append"):
            run_once.step_answer({}, False, {}, 1)

        saved = answers.get(record["id"])
        self.assertEqual(saved["belief"], "unsure")
        self.assertEqual(saved["landed"], "memory")
        self.assertTrue(answers.MEMORY_PATH.exists())
        self.assertEqual(answers.memory_facts()[-1]["confidence"], "存疑")
        self.assertEqual(stats_rules.read_events()[-1]["kind"], "answer_unsure")

    def test_step_waits_when_sleeping(self):
        answers.add("话题", "问题", "答一句")
        stats_rules.STATE_PATH.write_text(
            json.dumps(
                {
                    "status": {"satiety": 60, "fatigue": 90, "focus": 60},
                    "personality": {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50},
                    "trust": 50,
                    "pantry": 0,
                    "round": 0,
                }
            ),
            encoding="utf-8",
        )
        with mock.patch.object(answers, "judge_answer") as judge:
            result = run_once.step_answer({}, False, {}, 1)
        judge.assert_not_called()
        self.assertEqual(result["count"], 0)

    def _read_answer(self, text: str = "旧说法") -> dict:
        record = answers.add("话题", "问题", text)["answer"]
        answers.mark(record["id"], answers.STATUS_READ, read_ts="2026-12-01T00:00:00+08:00", landed="memory")
        return record

    def test_revision_accept_marks_old(self):
        old = self._read_answer()
        answers.revise(old["id"], "新说法")
        self._state(trust=50)
        with mock.patch.object(answers, "judge_revision", return_value={"attitude": "accept", "reply": "那就按新的"}), \
                mock.patch.object(run_once.chat_memory, "append"):
            run_once.step_answer({}, False, {}, 2)

        self.assertEqual(answers.get(old["id"])["status"], answers.STATUS_SUPERSEDED)
        self.assertEqual(answers.get(old["id"])["note"], "后被更正")
        latest = answers.list_all()[-1]
        self.assertEqual(latest["status"], answers.STATUS_READ)
        self.assertEqual(latest["landed"], "memory")
        event = stats_rules.read_events()[-1]
        self.assertEqual(event["kind"], "answer_revise_accept")
        self.assertEqual(event["deltas"]["trust"], -4)

    def test_revision_resist_keeps_old(self):
        old = self._read_answer()
        answers.revise(old["id"], "新说法")
        self._state(trust=70)
        with mock.patch.object(
            answers, "judge_revision", return_value={"attitude": "resist", "reply": "你上次不是这么说的"}
        ), mock.patch.object(run_once.chat_memory, "append"):
            run_once.step_answer({}, False, {}, 2)

        kept = answers.get(old["id"])
        self.assertEqual(kept["status"], answers.STATUS_READ)
        self.assertIsNone(kept.get("superseded_by"))
        latest = answers.list_all()[-1]
        self.assertEqual(latest["status"], answers.STATUS_DISPUTED)
        self.assertEqual(latest["note"], "待考")
        self.assertEqual(stats_rules.read_events()[-1]["kind"], "answer_revise_resist")

    def test_revision_unsure_marks_both(self):
        old = self._read_answer()
        answers.revise(old["id"], "新说法")
        self._state(trust=50)
        with mock.patch.object(answers, "judge_revision", return_value={"attitude": "unsure", "reply": "两边都说得通"}), \
                mock.patch.object(run_once.chat_memory, "append"):
            run_once.step_answer({}, False, {}, 2)

        self.assertEqual(answers.get(old["id"])["status"], answers.STATUS_DISPUTED)
        latest = answers.list_all()[-1]
        self.assertEqual(latest["status"], answers.STATUS_DISPUTED)
        self.assertEqual(latest["note"], "存疑")
        self.assertEqual(stats_rules.read_events()[-1]["kind"], "answer_revise_unsure")

    def test_second_correction_costs_more(self):
        old = self._read_answer()
        first = answers.revise(old["id"], "第一次改")["answer"]
        answers.mark(first["id"], answers.STATUS_READ, read_ts="2026-12-02T00:00:00+08:00")
        answers.revise(first["id"], "第二次改")
        self._state(trust=50)
        with mock.patch.object(answers, "judge_revision", return_value={"attitude": "resist", "reply": "又改？"}), \
                mock.patch.object(run_once.chat_memory, "append"):
            run_once.step_answer({}, False, {}, 3)

        self.assertEqual(stats_rules.read_events()[-1]["deltas"]["trust"], -6)


class KnockTests(_Base):
    def test_cooldown_and_stats(self):
        with mock.patch.object(knock.llm_pool, "chat", return_value="谁啊？"), \
                mock.patch.object(knock.chat_memory, "append") as said:
            first = knock.knock(1)
            self.assertTrue(first["ok"])
            self.assertLessEqual(len(first["line"]), knock.MAX_LINE_CHARS)
            second = knock.knock(1)
            self.assertFalse(second["ok"])
            self.assertIn("刚敲过", second["error"])
            said.assert_called_once()

        event = stats_rules.read_events()[-1]
        self.assertEqual(event["kind"], "knock")
        # 三围照旧；情绪另记（默认疲惫 20 < 75，只有“吓了一跳”）
        self.assertEqual(
            {key: event["deltas"][key] for key in ("fatigue", "focus")},
            {"fatigue": 1, "focus": -1},
        )
        self.assertEqual(event["deltas"].get("surprise"), 30)

    def test_silent_when_model_fails(self):
        with mock.patch.object(knock.llm_pool, "chat", side_effect=RuntimeError("boom")):
            result = knock.knock(1)
        self.assertFalse(result["ok"])
        self.assertIn("没应声", result["error"])
        self.assertEqual(knock.cooldown_left(), 0)

    def test_awake_tap_skips_model_and_cooldown(self):
        with mock.patch.object(knock.llm_pool, "chat") as said:
            self.assertTrue(knock.tap(1)["ok"])
            self.assertTrue(knock.tap(1)["ok"])
            said.assert_not_called()
        events = [e for e in stats_rules.read_events() if e["kind"] == "knock"]
        self.assertEqual(events[-1]["label"], "被连敲三下")
        self.assertEqual(
            {key: events[-1]["deltas"][key] for key in ("fatigue", "focus")},
            {"fatigue": 1, "focus": -1},
        )
        self.assertEqual(knock.cooldown_left(), 0)


class DoorNoteTests(_Base):
    def test_note_is_kept_with_lock(self):
        door.set_locked(True, "夜里别出门")
        self.assertTrue(door.locked())
        self.assertEqual(door.note()["note"], "夜里别出门")
        door.set_locked(False, "")
        self.assertFalse(door.locked())
        self.assertEqual(door.note()["note"], "")


class FeedWithdrawTests(_Base):
    def _add(self, url: str = "https://example.com/a") -> dict:
        with mock.patch.object(feeds.page, "fetch_html", return_value="<html><title>标题</title></html>"):
            return feeds.add(url, "", 3)["feed"]

    def test_only_pending_can_be_withdrawn(self):
        feed = self._add()
        chat_memory.append("user", f"投喂：{feed['title']}")
        self.assertTrue(feeds.withdraw(feed["id"])["ok"])
        self.assertEqual(feeds.pending(), [])
        self.assertEqual(feeds.load(), [])
        # 对话流里那句投喂也要一起消失，不然她像还欠着一句没回
        self.assertEqual(chat_memory.read_all(), [])
        self.assertEqual(chat_memory.read_rows(), [])

        taken = self._add("https://example.com/b")
        chat_memory.append("user", f"投喂：{taken['title']}")
        feeds.mark(taken["id"], feeds.STATUS_TAKEN)
        result = feeds.withdraw(taken["id"])
        self.assertFalse(result["ok"])
        self.assertIn("动过", result["error"])
        self.assertEqual(len(chat_memory.read_all()), 1)


class QuestionLinkTests(_Base):
    def test_add_dedupes_by_question_id(self):
        # 同一个 question_id，哪怕 topic/query 换了说法，也算答过了
        q = questions.ask("她问的原话", "原话题")["question"]
        first = answers.add("原话题", "她问的原话", "第一次答", question_id=q["id"])
        self.assertTrue(first["ok"])
        again = answers.add("换个话题", "换个问法", "第二次答", question_id=q["id"])
        self.assertFalse(again["ok"])
        self.assertIn("答过了", again["error"])

    def test_known_context_includes_memory_facts(self):
        answers.MEMORY_PATH.write_text(
            json.dumps(
                {
                    "version": 1,
                    "facts": [
                        {"text": "测试话题XYZ 已经确认过了", "topic": "测试话题XYZ", "source": "据养育人说"},
                        {"text": "无关内容", "topic": "别的", "source": "据养育人说"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        ctx = answers.known_context("测试话题XYZ")
        self.assertIn("测试话题XYZ 已经确认过了", ctx)
        self.assertNotIn("无关内容", ctx)

    def test_step_answer_marks_question_read(self):
        q = questions.ask("她问的", "话题")["question"]
        answers.add("话题", "她问的", "回答", question_id=q["id"])
        self._state(trust=50)
        with mock.patch.object(answers, "judge_answer", return_value={"verdict": "weak", "reply": "嗯记下了"}), \
                mock.patch.object(run_once.chat_memory, "append"):
            result = run_once.step_answer({}, False, {}, 1)
        self.assertTrue(result["read"])
        self.assertEqual(questions.get(q["id"])["status"], questions.STATUS_READ)


    def test_revision_accept_drops_old_fact(self):
        old = answers.add("话题", "问题", "旧说法")["answer"]
        answers.mark(old["id"], answers.STATUS_READ, landed="memory")
        self.assertEqual(answers.land(old, 1), "memory")
        self.assertEqual(len(answers.memory_facts()), 1)

        revised = answers.revise(old["id"], "新说法")["answer"]
        self._state(trust=50)
        with mock.patch.object(answers, "judge_revision", return_value={"attitude": "accept", "reply": "那就按新的"}), \
                mock.patch.object(run_once.chat_memory, "append"):
            run_once.step_answer({}, False, {}, 2)

        facts = answers.memory_facts()
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]["answer_id"], revised["id"])
        self.assertEqual(facts[0]["text"], "新说法")


class BacklogCompileTests(_Base):
    def setUp(self):
        super().setUp()
        self.wiki = self.tmp / "wiki"
        self.wiki.mkdir()
        self._wiki_dir = wiki_compile.WIKI_DIR
        wiki_compile.WIKI_DIR = self.wiki

    def tearDown(self):
        wiki_compile.WIKI_DIR = self._wiki_dir
        super().tearDown()

    def _long_answer(self) -> dict:
        record = answers.add("作息", "你几点睡", "长" * (answers.LAND_CHARS + 1))["answer"]
        self.assertEqual(answers.land(record, 1), "compile_backlog")
        return record

    def _payload(self) -> str:
        return json.dumps(
            {
                "slug": "sleep",
                "entities": ["他"],
                "relations": [["他", "睡得", "晚"]],
                "assertions": ["他睡得晚"],
                "search_keywords": ["作息"],
                "confidence": 0.6,
                "related": [],
            },
            ensure_ascii=False,
        )

    def test_compile_moves_backlog_into_page(self):
        record = self._long_answer()
        self.assertEqual(len(answers.backlog_entries()), 1)
        with mock.patch.object(wiki_compile.llm_pool, "chat", return_value=self._payload()):
            summary = wiki_compile.run_answer_compile({}, False, limit=1)

        self.assertEqual(summary["compiled"], 1)
        self.assertEqual(summary["failed"], 0)
        # 编成页就从待编里拿掉，别越攒越多
        self.assertEqual(answers.backlog_entries(), [])
        page = (self.wiki / "sleep.md").read_text(encoding="utf-8")
        self.assertIn(f"keeper://answer/{record['id']}", page)
        self.assertIn("他睡得晚", page)
        self.assertIn("据养育人说", page)

    def test_compile_failure_keeps_backlog(self):
        self._long_answer()
        with mock.patch.object(wiki_compile.llm_pool, "chat", return_value=wiki_compile.llm_pool.BUSY_REPLY):
            summary = wiki_compile.run_answer_compile({}, False, limit=1)
        self.assertEqual(summary["compiled"], 0)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(len(answers.backlog_entries()), 1)

    def test_retarget_moves_page_to_new_answer(self):
        record = self._long_answer()
        with mock.patch.object(wiki_compile.llm_pool, "chat", return_value=self._payload()):
            wiki_compile.run_answer_compile({}, False, limit=1)
        changed = wiki_compile.retarget_answers(record["id"], "a_new")
        self.assertEqual(changed, 1)
        page = (self.wiki / "sleep.md").read_text(encoding="utf-8")
        self.assertIn("keeper://answer/a_new", page)
        self.assertNotIn(record["id"], page)

    def test_step_backlog_records_compile_event(self):
        self._long_answer()
        with mock.patch.object(
            wiki_compile, "run_answer_compile",
            return_value={"backlog": 1, "compiled": 1, "failed": 0},
        ):
            result = run_once.step_backlog({}, False, {}, 2)
        self.assertEqual(result["count"], 1)
        event = stats_rules.read_events()[-1]
        self.assertEqual(event["kind"], "compile")
        self.assertEqual(event["deltas"]["fatigue"], 3)

    def test_step_backlog_idle_without_backlog(self):
        self.assertEqual(run_once.step_backlog({}, False, {}, 1)["count"], 0)


if __name__ == "__main__":
    unittest.main()

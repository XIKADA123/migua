from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

AFTER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AFTER))

from miluan.core import paths
from miluan.core import stats_rules
from miluan.knowledge import chat_memory
from miluan.knowledge import questions
from miluan.pipeline import run_once


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        questions.QUESTIONS_PATH = self.tmp / "questions.json"
        questions.QUESTIONS_LOCK = self.tmp / "questions.lock"
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"
        paths.CHAT_PATH = self.tmp / "chat.jsonl"
        paths.CHAT_ARCHIVE_PATH = self.tmp / "chat_archive.jsonl"
        chat_memory.CHAT_LOCK = self.tmp / "chat.lock"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed(self, rows):
        questions.QUESTIONS_PATH.write_text(
            json.dumps({"version": 1, "questions": rows}, ensure_ascii=False), encoding="utf-8"
        )

    def _state(self, trust: int = 50):
        data = {
            "status": {"satiety": 60, "fatigue": 20, "focus": 60},
            "personality": {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50},
            "trust": trust,
            "pantry": 0,
            "round": 0,
            "updated_ts": None,
        }
        stats_rules.STATE_PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data


class QuestionLedgerTests(_Base):
    def test_ask_writes_asking_record(self):
        result = questions.ask("你平时几点睡", "作息", round_no=3)
        self.assertTrue(result["ok"])
        row = questions.pending()[0]
        self.assertEqual(row["question"], "你平时几点睡")
        self.assertEqual(row["status"], questions.STATUS_ASKING)
        self.assertEqual(row["topic"], "作息")
        self.assertEqual(row["round"], 3)

    def test_ask_clips_and_rejects_empty(self):
        self.assertFalse(questions.ask("")["ok"])
        long = questions.ask("字" * 200, "t")["question"]
        self.assertEqual(len(long["question"]), questions.MAX_QUESTION_CHARS)

    def test_can_ask_blocks_when_pending(self):
        questions.ask("q", "t")
        ok, reason = questions.can_ask()
        self.assertFalse(ok)
        self.assertIn("等你答", reason)

    def test_willingness_follows_state_not_clock(self):
        # 心气足、吃得饱、好奇高：十分钟前刚开过口也照样愿意开口——没有时间窗
        now = datetime(2026, 12, 12, 12, 0, 0).astimezone()
        self._seed([
            {"id": "q1", "question": "x", "status": "read",
             "ts": (now - timedelta(minutes=10)).isoformat()}
        ])
        state = {
            "status": {"satiety": 70, "fatigue": 10, "focus": 80},
            "personality": {"curiosity": 85, "caution": 40, "openness": 50, "stubbornness": 50},
            "trust": 70,
        }
        view = questions.willingness(state, now=now)
        self.assertGreaterEqual(view["score"], view["line"])
        ok, reason = questions.can_ask(state, now)
        self.assertTrue(ok, reason)

    def test_willingness_drops_when_tired_and_hungry(self):
        now = datetime(2026, 12, 12, 12, 0, 0).astimezone()
        state = {
            "status": {"satiety": 0, "fatigue": 60, "focus": 20},
            "personality": {"curiosity": 50, "caution": 60, "openness": 50, "stubbornness": 50},
            "trust": 50,
        }
        ok, reason = questions.can_ask(state, now)
        self.assertFalse(ok)
        self.assertIn("没心气", reason)

    def test_rebuff_pulls_willingness_down_then_fades(self):
        # 被拒是记住了一阵，不是永久记仇：越近越沉，两天后自己淡掉
        now = datetime(2026, 12, 12, 12, 0, 0).astimezone()
        state = {
            "status": {"satiety": 70, "fatigue": 10, "focus": 80},
            "personality": {"curiosity": 70, "caution": 40, "openness": 50, "stubbornness": 50},
            "trust": 60,
        }
        self._seed([{
            "id": "q1", "question": "x", "status": "dismissed",
            "dismissed_by": questions.DISMISSED_BY_KEEPER,
            "dismissed_ts": (now - timedelta(hours=1)).isoformat(),
        }])
        ok, reason = questions.can_ask(state, now)
        self.assertFalse(ok)
        self.assertIn("被拒过", reason)
        self._seed([{
            "id": "q1", "question": "x", "status": "dismissed",
            "dismissed_by": questions.DISMISSED_BY_KEEPER,
            "dismissed_ts": (now - timedelta(days=3)).isoformat(),
        }])
        self.assertTrue(questions.can_ask(state, now)[0])

    def test_chat_door_opens_below_ask_line(self):
        # 有点累、好奇也一般：顺口说一句还行，正经发问还不够心气
        now = datetime(2026, 12, 12, 12, 0, 0).astimezone()
        state = {
            "status": {"satiety": 60, "fatigue": 40, "focus": 60},
            "personality": {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50},
            "trust": 50,
        }
        self.assertTrue(questions.can_ask(state, now, kind=questions.KIND_CHAT)[0])
        self.assertFalse(questions.can_ask(state, now, kind=questions.KIND_ASK)[0])

    def test_ask_chat_kind_not_waiting_for_answer(self):
        # 闲聊只是她说一句：不进等待队列，也不算「她在问你」
        row = questions.ask("今天风挺大", "天气", kind=questions.KIND_CHAT)["question"]
        self.assertEqual(row["kind"], questions.KIND_CHAT)
        self.assertEqual(row["status"], questions.STATUS_SPOKEN)
        self.assertEqual(questions.pending(), [])

    def test_chat_gate_not_blocked_by_pending_ask(self):
        # 他还没答，她照样能顺口说两句：两条口子各算各的
        questions.ask("你平时几点睡", "作息")
        self.assertFalse(questions.can_ask(kind=questions.KIND_ASK)[0])
        self.assertTrue(questions.can_ask(kind=questions.KIND_CHAT)[0])

    def test_status_flow_asking_answered_read(self):
        q = questions.ask("q", "t")["question"]
        self.assertEqual(questions.get(q["id"])["status"], questions.STATUS_ASKING)
        questions.answered(q["id"], "a_1")
        self.assertEqual(questions.get(q["id"])["status"], questions.STATUS_ANSWERED)
        self.assertEqual(questions.get(q["id"])["answer_id"], "a_1")
        questions.read(q["id"])
        self.assertEqual(questions.get(q["id"])["status"], questions.STATUS_READ)

    def test_dismiss_asking_and_read(self):
        # 她还在等答的也可以晾：你不接这茬，要不要再问由她
        q = questions.ask("q", "t")["question"]
        self.assertTrue(questions.dismiss(q["id"])["ok"])
        self.assertEqual(questions.get(q["id"])["status"], questions.STATUS_DISMISSED)
        # 已经收起来的不能再收
        self.assertFalse(questions.dismiss(q["id"])["ok"])
        self.assertFalse(questions.dismiss("q_missing")["ok"])

        # 答过、读过的也能收
        q2 = questions.ask("q2", "t")["question"]
        questions.answered(q2["id"], "a_1")
        questions.read(q2["id"])
        self.assertTrue(questions.dismiss(q2["id"])["ok"])
        self.assertTrue(questions.get(q2["id"])["dismissed_ts"])

    def test_dismiss_as_topic_marks_topic(self):
        # 「作为话题」不是拒绝：标 topic，她在记忆里看到的是“当话题聊过”
        q = questions.ask("q", "t")["question"]
        self.assertTrue(questions.dismiss(q["id"], questions.DISMISSED_BY_TOPIC)["ok"])
        self.assertEqual(questions.get(q["id"])["dismissed_by"], questions.DISMISSED_BY_TOPIC)

    def test_read_keeps_dismissed(self):
        # 答了但还没读就点「不理」：她下一轮读完只补 read_ts，不能把这条重新挂回对话页
        q = questions.ask("q", "t")["question"]
        questions.answered(q["id"], "a_1")
        self.assertTrue(questions.dismiss(q["id"])["ok"])
        questions.read(q["id"])
        row = questions.get(q["id"])
        self.assertEqual(row["status"], questions.STATUS_DISMISSED)
        self.assertTrue(row["read_ts"])


class QuestionProposeTests(_Base):
    def test_propose_calls_llm_and_writes(self):
        with mock.patch.object(
            questions.llm_pool, "chat",
            return_value='{"ask": true, "question": "你几点睡", "topic": "作息"}',
        ):
            result = questions.propose({}, 1)
        self.assertTrue(result["asked"])
        pending = questions.pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["question"], "你几点睡")

    def test_propose_refuses_new_ask_while_pending(self):
        # 未答槽占着时她还能闲聊，但新问题必须先等上一个了结
        questions.ask("占着的问题", "t")
        with mock.patch.object(
            questions.llm_pool, "chat",
            return_value='{"ask": true, "kind": "ask", "question": "另一个问题", "topic": "t"}',
        ):
            result = questions.propose({}, 1)
        self.assertFalse(result["asked"])
        self.assertIn("等你答", result["detail"])
        self.assertEqual(len(questions.pending()), 1)

    def test_propose_chat_kind_stays_out_of_pending(self):
        with mock.patch.object(
            questions.llm_pool, "chat",
            return_value='{"ask": true, "kind": "chat", "question": "今天风真大", "topic": "天气"}',
        ):
            result = questions.propose({}, 1)
        self.assertTrue(result["asked"])
        self.assertEqual(result["kind"], questions.KIND_CHAT)
        self.assertEqual(questions.pending(), [])

    def test_propose_skips_when_model_says_no(self):
        with mock.patch.object(questions.llm_pool, "chat", return_value='{"ask": false}'):
            result = questions.propose({}, 1)
        self.assertFalse(result["asked"])
        self.assertEqual(questions.pending(), [])


class QuestionStepTests(_Base):
    def test_step_question_records_event_and_chat(self):
        self._state(trust=50)
        said = []
        with mock.patch.object(
            questions, "propose",
            return_value={"asked": True, "question": {"id": "q1", "question": "你几点睡", "topic": "作息"},
                          "detail": "她问：你几点睡"},
        ), mock.patch.object(run_once.chat_memory, "append", side_effect=lambda role, text: said.append((role, text))):
            result = run_once.step_question({}, False, {}, 1)
        self.assertTrue(result["asked"])
        self.assertEqual(said, [("assistant", "你几点睡")])
        event = stats_rules.read_events()[-1]
        self.assertEqual(event["kind"], "question_ask")
        self.assertEqual(event["question_id"], "q1")

    def test_step_question_chat_records_chat_event(self):
        self._state(trust=50)
        said = []
        with mock.patch.object(
            questions, "propose",
            return_value={"asked": True, "kind": questions.KIND_CHAT,
                          "question": {"id": "q2", "kind": questions.KIND_CHAT,
                                       "question": "今天风真大", "topic": "天气"},
                          "detail": "她顺口说：今天风真大"},
        ), mock.patch.object(run_once.chat_memory, "append", side_effect=lambda role, text: said.append((role, text))):
            result = run_once.step_question({}, False, {}, 1)
        self.assertTrue(result["asked"])
        self.assertEqual(said, [("assistant", "今天风真大")])
        event = stats_rules.read_events()[-1]
        self.assertEqual(event["kind"], "question_chat")
        self.assertEqual(event["deltas"], {"fatigue": 1, "satiety": -1, "curiosity": 1})

    def test_step_question_waits_when_sleeping(self):
        stats_rules.STATE_PATH.write_text(
            json.dumps(
                {"status": {"satiety": 60, "fatigue": 90, "focus": 60},
                 "personality": {"curiosity": 50, "caution": 50, "openness": 50, "stubbornness": 50},
                 "trust": 50, "pantry": 0, "round": 0},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with mock.patch.object(questions, "propose") as propose:
            result = run_once.step_question({}, False, {}, 1)
        propose.assert_not_called()
        self.assertFalse(result["asked"])


class QuestionContextTests(_Base):
    """她该记得自己问过什么、他答了什么、自己信没信——不然问完就忘、各说各的。"""

    def setUp(self):
        super().setUp()
        from miluan.knowledge import answers

        self._answers = answers
        answers.ANSWERS_PATH = self.tmp / "answers.json"
        answers.ANSWERS_LOCK = self.tmp / "answers.lock"
        answers.MEMORY_PATH = self.tmp / "miluan_memory.json"
        answers.MEMORY_LOCK = self.tmp / "memory.lock"

    def test_recent_thread_carries_question_answer_and_belief(self):
        answers = self._answers
        q = questions.ask("你最喜欢哪种花草", "兴趣爱好", round_no=1)["question"]
        ans = answers.add("兴趣爱好", "你最喜欢哪种花草", "彼岸花", question_id=q["id"], round_no=1)["answer"]
        questions.answered(q["id"], ans["id"])
        answers.mark(ans["id"], answers.STATUS_READ, belief="unsure", reply="像个人喜好")
        questions.read(q["id"])
        blob = "\n".join(questions.recent_thread())
        self.assertIn("你最喜欢哪种花草", blob)
        self.assertIn("彼岸花", blob)
        self.assertIn("将信将疑", blob)
        self.assertIn("像个人喜好", blob)

    def test_propose_blocks_duplicate_resolved_question(self):
        self._state(trust=50)
        old = (datetime.now().astimezone() - timedelta(hours=5)).isoformat()
        self._seed(
            [
                {
                    "id": "q_old",
                    "question": "你平时几点睡",
                    "topic": "作息",
                    "status": questions.STATUS_READ,
                    "answer_id": None,
                    "round": 0,
                    "ts": old,
                    "answered_ts": None,
                    "read_ts": None,
                }
            ]
        )
        with mock.patch.object(
            questions.llm_pool,
            "chat",
            return_value='{"ask": true, "question": "你平时几点睡觉", "topic": "作息"}',
        ):
            result = questions.propose({}, 2)
        self.assertFalse(result["asked"])
        self.assertIn("刚问过", result["detail"])

    def test_propose_still_allows_followup_on_unresolved(self):
        # 还没了结的问题不算“重问”，她可以追着问清楚
        self._state(trust=50)
        old = (datetime.now().astimezone() - timedelta(hours=5)).isoformat()
        self._seed(
            [
                {
                    "id": "q_old",
                    "question": "你平时几点睡",
                    "topic": "作息",
                    "status": questions.STATUS_ANSWERED,
                    "answer_id": None,
                    "round": 0,
                    "ts": old,
                    "answered_ts": old,
                    "read_ts": None,
                }
            ]
        )
        with mock.patch.object(
            questions.llm_pool,
            "chat",
            return_value='{"ask": true, "question": "那你周末也这个点睡吗", "topic": "作息"}',
        ):
            result = questions.propose({}, 2)
        self.assertTrue(result["asked"])

    def test_judge_reply_instructs_second_person(self):
        from miluan.knowledge import answers
        # 展示给养育人的评语是当面说的，必须用「你」：prompt 要叮嘱，传进去的字段也不能用「他」指代养育人
        self.assertIn("称呼他用「你」", answers.JUDGE_PROMPT)
        captured = {}

        def fake_chat(messages):
            captured["payload"] = messages[-1]["content"]
            return {"verdict": "weak", "reply": "你这说得太笼统"}

        with mock.patch.object(answers, "_chat", side_effect=fake_chat):
            judged = answers.judge_answer(
                {"query": "你几点睡", "topic": "作息", "answer": "随便"}, {}
            )
        self.assertEqual(judged["reply"], "你这说得太笼统")
        payload = json.loads(captured["payload"])
        self.assertIn("你答的", payload)
        self.assertNotIn("他答的", payload)


class QuestionSweepTests(_Base):
    """她读完判完、养育人晾着不接话：连看几轮自动收起，别堆在对话角落。"""

    def _read_question(self, qid="q1", **over):
        now = datetime.now().astimezone()
        base = {
            "id": qid, "question": "你几点睡", "topic": "作息",
            "status": questions.STATUS_READ, "answer_id": "a1",
            "ts": now.isoformat(), "answered_ts": now.isoformat(),
            "read_ts": now.isoformat(),
        }
        base.update(over)
        self._seed([base])

    def test_sweep_counts_up_and_dismisses_after_threshold(self):
        self._read_question()
        r1 = questions.sweep_stale()
        self.assertEqual(r1["touched"], 1)
        self.assertEqual(r1["dismissed"], [])
        self.assertEqual(questions.get("q1")["stale_rounds"], 1)
        questions.sweep_stale()
        self.assertEqual(questions.get("q1")["stale_rounds"], 2)
        r3 = questions.sweep_stale()
        self.assertEqual(len(r3["dismissed"]), 1)
        row = questions.get("q1")
        self.assertEqual(row["status"], questions.STATUS_DISMISSED)
        self.assertEqual(row.get("dismissed_by"), "auto")

    def test_sweep_resets_when_keeper_talks_after_read(self):
        now = datetime.now().astimezone()
        self._read_question(
            read_ts=(now - timedelta(hours=2)).isoformat(),
            stale_rounds=2,
        )
        # 养育人在她读完之后又发过话：算接了话，计数清零、不收
        r = questions.sweep_stale((now - timedelta(hours=1)).isoformat())
        self.assertEqual(r["dismissed"], [])
        self.assertEqual(questions.get("q1")["stale_rounds"], 0)
        self.assertEqual(questions.get("q1")["status"], questions.STATUS_READ)

    def test_explicit_dismiss_marks_keeper_and_no_event(self):
        # 主动点「不理」表明了态度：标 keeper，不在这里触发降开放
        self._read_question()
        self.assertTrue(questions.dismiss("q1")["ok"])
        self.assertEqual(questions.get("q1")["dismissed_by"], "keeper")
        self.assertEqual(stats_rules.read_events(), [])

    def test_step_sweep_drops_openness_on_auto_dismiss(self):
        self._state(trust=50)
        self._read_question(stale_rounds=2)  # 差一轮到阈值
        result = run_once.step_sweep({}, False, {}, 1)
        self.assertEqual(result["dismissed"], 1)
        event = stats_rules.read_events()[-1]
        self.assertEqual(event["kind"], "question_ignored")
        state = stats_rules.load_state()
        self.assertEqual(state["personality"]["openness"], 49)

    def test_step_sweep_skips_on_dry_run(self):
        result = run_once.step_sweep({}, True, {}, 1)
        self.assertEqual(result["dismissed"], 0)
        self.assertEqual(stats_rules.read_events(), [])


if __name__ == "__main__":
    unittest.main()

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

# 八条异常路径回归：全用临时目录和打桩，不碰真实 progress/queue/state/wiki，也不发网络请求
from miluan.core import config
from miluan.core import capacity
from miluan.harvest import curiosity
from miluan.harvest import filter
from miluan.harvest import interrupt
from miluan.llm import llm_pool
from miluan.harvest import meta_decide
from miluan.core import paths as paths_module
from miluan.core import progress_store
from miluan.knowledge import qa
from miluan.harvest import queue_recover
from miluan.harvest import queue_store
from miluan.core import stats_rules


class PathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_1_bad_progress_state_heals(self):
        progress_store.PROGRESS_PATH = self.tmp / "progress.json"
        progress_store.PROGRESS_PATH.write_text(
            json.dumps({"state": "BROKEN", "round": 3, "current_step": None, "partial": False}),
            encoding="utf-8",
        )
        data = progress_store.read_progress_unlocked()
        self.assertEqual(data["state"], progress_store.SLEEPING)
        self.assertEqual(data["round"], 3)

    def test_2_bad_queue_file_falls_back(self):
        queue_store.QUEUE_PATH = self.tmp / "queue.json"
        queue_store.ARCHIVE_PATH = self.tmp / "queue_archive.jsonl"
        queue_store.QUEUE_LOCK = self.tmp / "queue.lock"
        queue_store.QUEUE_PATH.write_text("not json", encoding="utf-8")
        stats = queue_recover.recover_queue()
        data = json.loads(queue_store.QUEUE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["messages"], [])
        self.assertEqual(data["dead_letter"], [])
        self.assertEqual(stats["failed"], 0)

    def test_3_bad_state_file_reprojects(self):
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"
        stats_rules.STATE_PATH.write_text("{bad json", encoding="utf-8")
        state = stats_rules.load_state()
        self.assertEqual(state["status"], stats_rules.INITIAL_STATUS)
        self.assertEqual(state["personality"], stats_rules.INITIAL_PERSONALITY)

    def test_4_batch_poll_failure_marks_job(self):
        marks = []
        filter.batch_api.pending_jobs = lambda: [{"job_id": "job-1", "submit_ts": "2026-12-06T00:00:00+08:00"}]
        filter.batch_api.poll = lambda job: {"status": "failed"}
        filter.batch_api.mark_job = lambda job_id, **fields: marks.append((job_id, fields))
        result = filter.fetch_pending(config.load_diet())
        self.assertEqual(result["failed"], 1)
        self.assertEqual(marks[0][1]["status"], "failed")

    def test_5_llm_error_codes_split(self):
        # 限流类冷却一分钟，额度类冷却到次日零点，未点名错误走短冷却
        self.assertEqual(llm_pool._cooldown_for("1302"), llm_pool.RATE_LIMIT_COOLDOWN_SECONDS)
        self.assertEqual(llm_pool._cooldown_for("1305"), llm_pool.RATE_LIMIT_COOLDOWN_SECONDS)
        # 额度类冷却到次日零点：离零点不足一小时时会小于 3600，所以只看区间
        daily = llm_pool._cooldown_for("1113")
        self.assertGreater(daily, 0)
        self.assertLessEqual(daily, 86400)
        self.assertEqual(llm_pool._cooldown_for("9999"), llm_pool.SHORT_COOLDOWN_SECONDS)

    def test_5b_error_code_extracted_from_response(self):
        class _Resp:
            def __init__(self, payload):
                self._payload = payload

            def json(self):
                return self._payload

        exc = Exception("boom")
        exc.response = _Resp({"error": {"code": "1113", "message": "实名认证"}})
        self.assertEqual(llm_pool._error_code(exc), "1113")

        self.assertIsNone(llm_pool._error_code(Exception("boom")))

        class _BadResp:
            def json(self):
                raise ValueError("not json")

        bad = Exception("boom")
        bad.response = _BadResp()
        self.assertIsNone(llm_pool._error_code(bad))

    def test_6_empty_wiki_still_chats(self):
        qa.WIKI_DIR = self.tmp / "wiki"
        qa.WIKI_DIR.mkdir()
        calls = []
        from miluan.knowledge import chat_memory

        with mock.patch.object(chat_memory.paths, "CHAT_PATH", self.tmp / "chat.jsonl"), \
             mock.patch.object(chat_memory.paths, "CHAT_ARCHIVE_PATH", self.tmp / "chat_archive.jsonl"), \
             mock.patch.object(chat_memory, "CHAT_LOCK", self.tmp / "chat.lock"), \
             mock.patch.object(
                 qa.llm_pool, "chat",
                 side_effect=lambda messages, temperature=0.6: calls.append(messages) or "没翻到，不过陪你聊两句还是可以的。",
             ):
            result = qa.ask("今天过得怎么样")
        self.assertEqual(result["answer"], "没细看过，不过陪你聊两句还是可以的。")
        self.assertNotIn("没翻到", result["answer"])
        self.assertEqual(result["sources"], [])
        self.assertEqual(len(calls), 1)
        system = calls[0][0]["content"]
        self.assertIn("四不像", system)
        self.assertIn("怎么接", calls[0][-1]["content"])
        self.assertEqual(qa.tidy_reply("我没查到相关资料，不知道。", 60), "没细看过，不知道。")
        self.assertEqual(qa.tidy_reply("没有相关资料。我不知道。", 60), "没细看过。我不知道。")

    def test_6b_reply_target_reaches_search_and_prompt(self):
        original = "脑机接口那段我只看到一半，信号处理没看明白。"
        with mock.patch.object(qa, "load_pages", return_value=[]), \
             mock.patch.object(qa, "rank_pages", return_value=[]) as ranked:
            qa.pick_pages("这个技术为什么难", reply_to=original)
        self.assertIn(original, ranked.call_args.args[1])

        from miluan.knowledge import voice

        messages = voice.build("为什么难", [], [], reply_to=original)
        self.assertIn(original, messages[-1]["content"])
        self.assertIn("先接住那句", messages[-1]["content"])

    def test_6c_queue_preserves_reply_target(self):
        queue_store.QUEUE_PATH = self.tmp / "queue.json"
        queue_store.ARCHIVE_PATH = self.tmp / "queue_archive.jsonl"
        queue_store.QUEUE_LOCK = self.tmp / "queue.lock"
        original = "我刚才说到脑机接口。"
        with mock.patch.object(qa, "ask", return_value={"answer": "嗯。"}) as asked:
            message = queue_store.enqueue("为什么难", reply_to=original, reply_ts="2026-12-11T17:00:00+08:00")
            interrupt._answer_message(message, {"action": "QUEUE_AFTER_STEP", "reason": "稍后再回"})
        self.assertEqual(asked.call_args.kwargs["reply_to"], original)
        self.assertEqual(asked.call_args.kwargs["reply_ts"], "2026-12-11T17:00:00+08:00")

    def test_6d_pivot_drops_reply_target(self):
        # 他说“算了，聊别的”时：原话照旧摆给她，但同时明说该放下就放下，不再靠一张词表判 pivot
        from miluan.knowledge import voice

        original = "脑机接口技术发展，可以结合动物的光感机制研究。"
        question = "那还是算了，聊别的吧，这个我没太多了解"

        messages = voice.build(question, [], [], reply_to=original)
        self.assertIn(original, messages[-1]["content"])
        self.assertIn("放下", messages[-1]["content"])

        with mock.patch.object(qa, "load_pages", return_value=[]):
            self.assertEqual(qa.pick_pages(question, reply_to=original), [])

    def test_7_two_refusals_force_queue(self):
        calls = []
        messages = [
            {"status": "refused", "last_decision": "REFUSE"},
            {"status": "refused", "last_decision": "REFUSE"},
        ]
        with mock.patch.object(interrupt.llm_pool, "chat", side_effect=lambda messages, temperature=0.6: calls.append(1) or "{}"):
            decision = interrupt.decide("forage", True, {"content": "插一句"}, messages)
        self.assertEqual(decision["action"], "QUEUE_AFTER_STEP")
        self.assertEqual(calls, [])

    def test_8_processing_reset_and_dead_letter(self):
        queue_store.QUEUE_PATH = self.tmp / "queue.json"
        queue_store.ARCHIVE_PATH = self.tmp / "queue_archive.jsonl"
        queue_store.QUEUE_LOCK = self.tmp / "queue.lock"

        first = queue_store.enqueue("第一次崩溃")
        queue_store.update_status(first["id"], "processing")
        second = queue_store.enqueue("第三次崩溃")
        queue_store.update_status(second["id"], "processing", attempts=2)

        stats = queue_recover.recover_queue()
        data = queue_store.list_queue()
        self.assertEqual(stats["reset"], 1)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(data["messages"][0]["status"], "pending")
        self.assertEqual(data["messages"][0]["attempts"], 1)
        self.assertEqual(data["dead_letter"][0]["status"], "failed")
        self.assertEqual(data["dead_letter"][0]["attempts"], 3)

    def test_8b_cancel_pending_message(self):
        # 撤回还没回的消息：从队列里消失、归档为 cancelled，且不再被 handle_pending 捡起来
        queue_store.QUEUE_PATH = self.tmp / "queue.json"
        queue_store.ARCHIVE_PATH = self.tmp / "queue_archive.jsonl"
        queue_store.QUEUE_LOCK = self.tmp / "queue.lock"

        pending = queue_store.enqueue("先别回了")
        done = queue_store.enqueue("这条已回")
        queue_store.update_status(done["id"], "done", result_answer="回了", processed_ts="2026-12-13T00:00:00+08:00")

        cancelled = queue_store.cancel(pending["id"])
        self.assertIsNotNone(cancelled)
        self.assertEqual(cancelled["status"], "cancelled")

        data = queue_store.list_queue()
        ids = [m["id"] for m in data["messages"]]
        self.assertNotIn(pending["id"], ids)
        self.assertIn(done["id"], ids)

        # 已 done 的撤不掉
        self.assertIsNone(queue_store.cancel(done["id"]))

        # worker 只会捡 pending，撤回后队列空了，不会再答
        outcome = interrupt.handle_pending("forage", True)
        self.assertEqual(outcome["processed"], 0)

    def test_9_chat_renews_deadline_per_attempt(self):
        # 上一个 key 耗掉整段超时后，换道必须重新计时，否则后面的 key 会被一起判死
        deadlines = []

        def fake_acquire(keys, deadline):
            deadlines.append(deadline)
            return "key_1" if len(deadlines) == 1 else "key_2"

        def fake_call(key, messages, temperature, retry_on_timeout):
            if key == "bad":
                raise llm_pool.KeyFailed("连续异常", 0.01)
            return "ok"

        clock = {"value": 1000.0}

        def fake_monotonic():
            clock["value"] += 20.0
            return clock["value"]

        with mock.patch.object(llm_pool.time, "monotonic", side_effect=fake_monotonic), \
             mock.patch.object(llm_pool, "load_keys", return_value={"key_1": "bad", "key_2": "good"}), \
             mock.patch.object(llm_pool, "_acquire", side_effect=fake_acquire), \
             mock.patch.object(llm_pool, "_call_key", side_effect=fake_call), \
             mock.patch.object(llm_pool, "_penalize"), \
             mock.patch.object(llm_pool, "_release"):
            answer = llm_pool.chat([{"role": "user", "content": "hi"}])

        self.assertEqual(answer, "ok")
        self.assertEqual(len(deadlines), 2)
        self.assertGreater(deadlines[1] - deadlines[0], 5)

    def test_10_sleep_recovers_fatigue(self):
        # 醒着疲惫不会自己降，只有睡着才回
        awake = stats_rules.compute_decay(2)
        self.assertNotIn("fatigue", awake)
        self.assertLess(awake["satiety"], 0)
        asleep = stats_rules.compute_decay(2, sleeping=True)
        self.assertLess(asleep["fatigue"], 0)
        self.assertLess(asleep["satiety"], 0)

    def test_11_curiosity_parses_and_falls_back(self):
        wiki = self.tmp / "wiki"
        wiki.mkdir()
        (wiki / "a.md").write_text(
            "---\nsearch_keywords:\n- vector database\n- agent memory\n---\n\n# a\n", encoding="utf-8"
        )
        diet = {"curiosity": {"enabled": True, "max_queries": 3}}
        reply = '```json\n{"thought":"想弄明白向量库","interests":[{"topic":"向量检索","query":"vector database","why":"最近总看到"}]}\n```'
        with mock.patch.object(paths_module, "WIKI_DIR", wiki), \
             mock.patch.object(curiosity, "CURIOSITY_PATH", self.tmp / "curiosity.jsonl"), \
             mock.patch.object(curiosity.llm_pool, "chat", return_value=reply):
            parsed = curiosity.propose(diet, {"status": {}}, 5)
            self.assertEqual(parsed["interests"][0]["query"], "vector database")
            self.assertFalse(parsed["fallback"])

            # 模型挂了要退回知识页关键词，而不是把这一轮空掉
            with mock.patch.object(curiosity.llm_pool, "chat", return_value=llm_pool.BUSY_REPLY):
                fallback = curiosity.propose(diet, {"status": {}}, 6)
            self.assertTrue(fallback["fallback"])
            self.assertEqual(fallback["interests"][0]["query"], "agent memory")
            self.assertEqual([r["round"] for r in curiosity.read_records()], [5, 6])

    def test_12_stale_in_flight_is_reclaimed(self):
        # 进程被杀后 in_flight 会留在文件里，过期必须自动收回
        state_file = self.tmp / "keys_state.json"
        state_file.write_text(
            json.dumps({"slots": {"key_1": {"in_flight": True, "in_flight_ts": 1, "fail_count": 0}}}),
            encoding="utf-8",
        )
        with mock.patch.object(llm_pool, "STATE_PATH", state_file):
            state = llm_pool._read_state({"key_1": "x"})
        self.assertFalse(state["slots"]["key_1"]["in_flight"])

    def test_13_decision_sees_compile_backlog(self):
        payload = meta_decide.build_input({"status": {}}, [], 5, 1.5, False, uncompiled=3)
        self.assertEqual(payload["uncompiled_entries"], 3)

    def test_17_chat_memory_roundtrip(self):
        from miluan.knowledge import chat_memory

        # 滚动窗口和全量档案都要指到临时目录，否则会写进真实聊天记录
        with mock.patch.object(chat_memory.paths, "CHAT_PATH", self.tmp / "chat.jsonl"), \
             mock.patch.object(chat_memory.paths, "CHAT_ARCHIVE_PATH", self.tmp / "chat_archive.jsonl"), \
             mock.patch.object(chat_memory, "CHAT_LOCK", self.tmp / "chat.lock"):
            chat_memory.append("user", "我叫阿初")
            chat_memory.append("assistant", "记住了，阿初。")
            rows = chat_memory.context(4)
            history = chat_memory.history(10)
        self.assertEqual([row["content"] for row in rows], ["我叫阿初", "记住了，阿初。"])
        self.assertEqual(rows[1]["role"], "assistant")
        self.assertEqual(len(history), 2)

    def test_18_dialogue_uses_all_context_layers(self):
        from miluan.knowledge import voice

        with mock.patch.object(voice, "current_note", return_value="当前状态与任务"), \
             mock.patch.object(voice, "doing_note", return_value="最近实际工作"), \
             mock.patch.object(voice, "interest_note", return_value="正在琢磨的事"), \
             mock.patch.object(voice, "chat_recall_note", return_value="召回的旧话"), \
             mock.patch.object(voice, "trace_note", return_value="相关留痕"), \
             mock.patch.object(voice, "operations_note", return_value="日报与队列"), \
             mock.patch.object(voice, "body_state", return_value={"prompt": "平常", "limit": 58}):
            messages = voice.build("你上次为什么说那句", [], [], topic="脑机接口", reply_to="她的原话")
        system = messages[0]["content"]
        for expected in ("当前状态与任务", "最近实际工作", "正在琢磨的事", "召回的旧话", "相关留痕", "日报与队列"):
            self.assertIn(expected, system)
        self.assertIn("她的原话", messages[-1]["content"])
        self.assertNotIn("这一问你记过的东西里没有", messages[-1]["content"])

    def test_19_current_note_covers_capacity_and_tasks(self):
        from miluan.knowledge import voice

        snapshot = {
            "round": 7,
            "status": "running",
            "steps": [{"name": "work", "status": "running", "detail": "正在读正文"}],
        }
        with mock.patch.object(voice.activity, "current_snapshot", return_value=snapshot), \
             mock.patch.object(voice.progress_store, "peek_progress", return_value={"round": 7, "state": "BUSY"}), \
             mock.patch.object(
                 voice.tasks, "open_summary",
                 return_value=[{"title": "长文", "chunk_done": 2, "chunk_total": 5, "stage": "reading"}],
             ), \
             mock.patch.object(voice.tasks, "ready_tasks", return_value=[{}]), \
             mock.patch.object(voice.config, "load_diet", return_value={"work": {"chunk_chars": 1500}}), \
             mock.patch.object(voice.capacity, "evaluate", return_value={"summary": "读得动 1500 字"}), \
             mock.patch.object(voice.stats_rules, "load_state", return_value={"personality": {"curiosity": 80}}):
            note = voice.current_note()
        for expected in ("第 7 轮", "正在读正文", "长文", "2/5", "读完没整理", "读得动 1500 字", "好奇 80"):
            self.assertIn(expected, note)

    def test_20_recall_uses_archive_and_trace(self):
        from miluan.knowledge import voice

        rows = [
            {"role": "user", "content": "我提过脑机接口", "ts": "2026-12-01T10:00:00+08:00"},
            {"role": "assistant", "content": "我记得。", "ts": "2026-12-01T10:00:01+08:00"},
        ]

        def fake_rows(path):
            if path == voice.paths.VISITS_PATH:
                return [{"ts": "2026-12-02T10:00:00+08:00", "note": "再想想", "turn_ts": rows[0]["ts"]}]
            if path == voice.paths.LOOKS_PATH:
                return [{"ms": 300000}]
            return []

        with mock.patch.object(voice.chat_memory, "read_all", return_value=rows), \
             mock.patch.object(voice.chat_memory, "context", return_value=[]), \
             mock.patch.object(voice, "_read_jsonl", side_effect=fake_rows), \
             mock.patch.object(voice.keeper_notes, "read_notes", return_value=[]):
            recalled = voice.chat_recall_note("我以前提过脑机接口吗")
            traced = voice.trace_note("你上次回看留了什么")
        self.assertIn("我提过脑机接口", recalled)
        self.assertIn("再想想", traced)
        self.assertIn("那一段原话", traced)
        self.assertIn("停留约 5.0 分钟", traced)

    def test_21_operations_note_reads_report_and_diet(self):
        from miluan.knowledge import voice
        from miluan.harvest import channels as voice_channels

        reports = self.tmp / "reports"
        reports.mkdir()
        (reports / "2026-12-11.json").write_text(json.dumps({
            "date": "2026-12-11",
            "totals": {"rounds": 18, "foraged_entries": 23, "batch_kept": 5, "compiled_pages": 2, "wiki_pages": 97},
        }), encoding="utf-8")
        with mock.patch.object(voice.paths, "REPORTS_DIR", reports), \
             mock.patch.object(
                 voice_channels, "sources",
                 return_value=[{"name": "少数派"}, {"name": "阮一峰的网络日志"}],
             ):
            note = voice.operations_note("今天收获多少，平时吃什么")
        self.assertIn("完整跑了 18 轮", note)
        self.assertIn("新编 2 页", note)
        self.assertIn("少数派、阮一峰的网络日志", note)

    def test_17b_reply_link_is_archived(self):
        from miluan.knowledge import chat_memory

        with mock.patch.object(chat_memory.paths, "CHAT_PATH", self.tmp / "chat.jsonl"), \
             mock.patch.object(chat_memory.paths, "CHAT_ARCHIVE_PATH", self.tmp / "chat_archive.jsonl"), \
             mock.patch.object(chat_memory, "CHAT_LOCK", self.tmp / "chat.lock"):
            chat_memory.append("user", "为什么这么说", reply_to="她的原话", reply_ts="2026-12-11T18:00:00+08:00")
            rows = chat_memory.read_all()
        self.assertEqual(rows[0]["reply_to"], "她的原话")
        self.assertEqual(rows[0]["reply_ts"], "2026-12-11T18:00:00+08:00")

    def test_14_schedule_follows_body(self):
        from datetime import datetime

        from miluan.server import nightwatch

        now = datetime.now().astimezone().isoformat(timespec="seconds")
        diet = {"wake": {"idle_retry_minutes": 15, "auto": True}, "work": {"chunk_chars": 1500}}
        workable = {"read_chunks": 2, "compile_pages": 1, "forage_items": 5}
        tired = {"read_chunks": 0, "compile_pages": 0, "forage_items": 0}
        worked = {"started_ts": now, "steps": [{"name": "work", "status": "done", "data": {"count": 2}}]}
        rested = {"started_ts": now, "steps": [{"name": "followup", "status": "done"}]}
        # 状态快照打桩，别让真实 state.json 里的疲惫值影响门控
        awake_state = {
            "status": {"satiety": 80, "fatigue": 20, "focus": 60},
            "personality": {},
            "pantry": 40,
            "sleeping": False,
        }

        with mock.patch.object(nightwatch.config, "load_diet", return_value=diet), \
             mock.patch.object(nightwatch, "_state_now", return_value=awake_state), \
             mock.patch.object(nightwatch, "_limits", return_value=workable), \
             mock.patch.object(nightwatch, "_last_round", return_value=worked), \
             mock.patch.object(
                 nightwatch.progress_store, "peek_progress",
                 return_value={"state": progress_store.SLEEPING, "last_wake_ts": now},
             ), \
             mock.patch.object(nightwatch, "today_rounds", return_value=7):
            awake = nightwatch.snapshot()
        self.assertTrue(awake["can_run"])
        self.assertTrue(awake["has_work"])
        self.assertEqual(awake["today_rounds"], 7)
        self.assertEqual(awake["seconds_left"], 0)
        self.assertTrue(awake["auto"])

        with mock.patch.object(nightwatch.config, "load_diet", return_value=diet), \
             mock.patch.object(nightwatch, "_state_now", return_value=awake_state), \
             mock.patch.object(nightwatch, "_limits", return_value=workable), \
             mock.patch.object(nightwatch, "_last_round", return_value=rested), \
             mock.patch.object(
                 nightwatch.progress_store, "peek_progress",
                 return_value={"state": progress_store.SLEEPING, "last_wake_ts": now},
             ):
            idle = nightwatch.snapshot()
        self.assertTrue(800 <= idle["seconds_left"] <= 900)
        self.assertFalse(idle["can_run"])

        with mock.patch.object(nightwatch.config, "load_diet", return_value=diet), \
             mock.patch.object(nightwatch, "_state_now", return_value=awake_state), \
             mock.patch.object(nightwatch, "_limits", return_value=tired), \
             mock.patch.object(
                 nightwatch.progress_store, "peek_progress",
                 return_value={"state": progress_store.SLEEPING, "last_wake_ts": now},
             ):
            asleep = nightwatch.snapshot()
        self.assertFalse(asleep["has_work"])
        self.assertFalse(asleep["can_run"])

        with mock.patch.object(nightwatch.config, "load_diet", return_value=diet), \
             mock.patch.object(nightwatch, "_state_now", return_value=awake_state), \
             mock.patch.object(nightwatch, "_limits", return_value=workable), \
             mock.patch.object(nightwatch, "_last_round", return_value=worked), \
             mock.patch.object(
                 nightwatch.progress_store, "peek_progress",
                 return_value={
                     "state": progress_store.BUSY,
                     "last_wake_ts": now,
                     "updated_ts": progress_store.now_iso(),
                 },
             ):
            busy = nightwatch.snapshot()
        self.assertTrue(busy["busy"])
        self.assertFalse(busy["can_run"])

    def test_15_forage_skips_seen_links(self):
        from miluan.harvest import forage

        diet = {
            "forage": {
                "shallow_max_items": 5,
                "medium_max_items": 10,
                "deep_max_items": 20,
                "request_timeout_seconds": 5,
                "sources": [],
            },
            "curiosity": {"results_per_query": 2},
        }
        rows = [
            {"title": "旧", "link": "https://a", "source": "x"},
            {"title": "新", "link": "https://b", "source": "x"},
        ]
        with mock.patch.object(forage, "read_sources", return_value=[{"name": "x", "url": "https://x"}]), \
             mock.patch.object(forage, "_entries_of", return_value=rows):
            picked = list(forage.iter_entries(diet, "shallow", [], skip_links={"https://a"}))
        self.assertEqual([item["link"] for item in picked], ["https://b"])

    def test_16_submitted_candidates_are_not_resubmitted(self):
        from miluan.harvest import filter as filter_module

        batch_dir = self.tmp / "batch"
        batch_dir.mkdir()
        candidates = batch_dir / "candidates_1.jsonl"
        candidates.write_text(
            json.dumps({"link": "https://old", "title": "旧"}, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (batch_dir / "raw_1.jsonl").write_text(
            "\n".join(
                json.dumps(row, ensure_ascii=False)
                for row in ({"link": "https://old", "title": "旧"}, {"link": "https://new", "title": "新"})
            )
            + "\n",
            encoding="utf-8",
        )
        with mock.patch.object(filter_module, "BATCH_DIR", batch_dir), \
             mock.patch.object(
                 filter_module.batch_api, "read_ledger",
                 return_value={"jobs": [{"status": "submitted", "candidates_path": str(candidates)}]},
             ):
            picked = filter_module.collect_candidates()
        self.assertEqual([row["link"] for row in picked], ["https://new"])


    def test_22_forage_fills_pantry_instead_of_mouth(self):
        forage = stats_rules.unit_deltas("forage")
        self.assertEqual(forage.get("pantry"), stats_rules.PANTRY_PER_FORAGE)
        self.assertNotIn("satiety", forage)
        eat = stats_rules.unit_deltas("eat")
        self.assertEqual(eat.get("satiety"), 1)
        self.assertEqual(eat.get("pantry"), -1)

    def test_23_decay_only_recovers_fatigue_asleep(self):
        # 断言跟着规则走，不锁死某个数字：调平衡时只改 stats_rules
        awake = stats_rules.compute_decay(4, sleeping=False)
        sleep = stats_rules.compute_decay(4, sleeping=True)
        self.assertEqual(awake.get("satiety"), 4 * stats_rules.STATUS_DECAY_AWAKE["satiety"])
        self.assertNotIn("fatigue", awake)
        self.assertEqual(sleep.get("satiety"), 4 * stats_rules.STATUS_DECAY_SLEEP["satiety"])
        self.assertEqual(sleep.get("fatigue"), 4 * stats_rules.STATUS_DECAY_SLEEP["fatigue"])
        self.assertEqual(sleep.get("focus"), 4 * stats_rules.STATUS_DECAY_SLEEP["focus"])

    def test_24_pantry_projection_is_capped(self):
        state = stats_rules.project([{"deltas": {"pantry": 400}}])
        self.assertEqual(state["pantry"], stats_rules.PANTRY_CAP)
        state = stats_rules.project([{"deltas": {"pantry": 6}}, {"deltas": {"pantry": -20}}])
        self.assertEqual(state["pantry"], 0)

    def test_25_auto_eat_fills_to_target_without_fatigue(self):
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"
        stats_rules.record("forage", "觅食完成", 1, dose=30)
        before = stats_rules.load_state()
        self.assertEqual(before["pantry"], stats_rules.PANTRY_CAP)
        self.assertEqual(before["status"]["satiety"], 60)
        # 饱腹 55 才开始吃，目标 85：先饿下去，再看它吃到哪
        stats_rules.record("read", "读一段", 1, dose=6)
        event = stats_rules.auto_eat(1)
        self.assertIsNotNone(event)
        self.assertEqual(event["dose"], 31)
        # 情绪不随剂量放大，只验三围与粮仓这两笔
        self.assertEqual(
            {key: event["deltas"][key] for key in ("satiety", "pantry")},
            {"satiety": 31, "pantry": -31},
        )
        after = stats_rules.load_state()
        self.assertEqual(after["status"]["satiety"], 85)
        self.assertEqual(after["pantry"], stats_rules.PANTRY_CAP - 31)
        self.assertIsNone(stats_rules.auto_eat(1))

    def test_25b_mood_decays_by_half_life(self):
        # 羞的半衰期是 20 分钟：40 分（两倍）之后应该只剩 10–20 之间，取 20 附近
        now = datetime.now().astimezone()
        half = now - timedelta(seconds=stats_rules.MOOD_HALF_LIFE["shy"])
        state = stats_rules.project(
            [
                {"ts": half.isoformat(), "deltas": {"shy": 40}},
                {"ts": now.isoformat(), "deltas": {"joy": 0}},
            ]
        )
        self.assertAlmostEqual(state["mood"]["shy"], 20, delta=2)

    def test_25c_gaze_adds_shy(self):
        event = stats_rules.record("gaze", "被盯着看", 1)
        self.assertEqual(event["deltas"].get("shy"), 10)

    def test_25d_anger_suppresses_shy(self):
        # 被盯着看攒到害羞，再被敲：怒气要把害羞压下去，不能又怒又羞
        for _ in range(4):
            stats_rules.record("gaze", "被盯着看", 1)
        stats_rules.record("knock", "被敲门叫醒", 1, mood={"anger": 66})
        mood = stats_rules.load_state()["mood"]
        self.assertLessEqual(mood["shy"], 13)

    def test_26_fatigue_gate_narrows_capacity(self):
        personality = dict(stats_rules.INITIAL_PERSONALITY)
        rested = capacity.evaluate(
            {"status": {"satiety": 80, "fatigue": 30, "focus": 80}, "personality": personality, "pantry": 40}
        )
        self.assertEqual(rested["gate"], "ok")
        self.assertGreater(rested["limits"]["read_chunks"], 0)
        rest = capacity.evaluate(
            {"status": {"satiety": 80, "fatigue": 75, "focus": 80}, "personality": personality, "pantry": 40}
        )
        self.assertEqual(rest["gate"], "rest")
        self.assertEqual(rest["limits"]["read_chunks"], 0)
        self.assertEqual(rest["limits"]["compile_pages"], 0)
        self.assertEqual(rest["limits"]["forage_items"], 0)
        deep = capacity.evaluate(
            {"status": {"satiety": 80, "fatigue": 90, "focus": 80}, "personality": personality, "pantry": 40}
        )
        self.assertEqual(deep["gate"], "deep")
        starve = capacity.evaluate(
            {"status": {"satiety": 0, "fatigue": 90, "focus": 80}, "personality": personality, "pantry": 0}
        )
        self.assertEqual(starve["limits"]["forage_items"], 3)

    def test_27_meta_decision_sees_pantry_and_gate(self):
        payload = meta_decide.build_input(
            {"status": {}, "pantry": 12}, [], 0, 0.5, False, capacity={"gate": "rest"}
        )
        self.assertEqual(payload["pantry"], 12)
        self.assertEqual(payload["fatigue_gate"], "rest")

    def test_28_sleep_runs_until_fatigue_wake_line(self):
        from miluan.server import nightwatch

        hours = nightwatch._sleep_hours({"satiety": 80, "fatigue": 70, "focus": 40}, {})
        expected = (70 - stats_rules.FATIGUE_WAKE) / -stats_rules.STATUS_DECAY_SLEEP["fatigue"]
        self.assertAlmostEqual(hours, expected, places=2)

    def test_29_rest_band_wakes_once_for_food(self):
        from miluan.server import nightwatch

        diet = {"wake": {"idle_retry_minutes": 15, "auto": True}, "work": {"chunk_chars": 1500}}
        state = {
            "status": {"satiety": 40, "fatigue": 75, "focus": 60},
            "personality": {},
            "pantry": 60,
            "sleeping": True,
        }
        tired = {"read_chunks": 0, "compile_pages": 0, "forage_items": 0}
        with mock.patch.object(nightwatch.config, "load_diet", return_value=diet), \
             mock.patch.object(nightwatch, "_state_now", return_value=state), \
             mock.patch.object(nightwatch, "_limits", return_value=tired), \
             mock.patch.object(
                 nightwatch.progress_store, "peek_progress",
                 return_value={"state": progress_store.SLEEPING},
             ):
            snap = nightwatch.snapshot()
        self.assertEqual(snap["gate"], "rest")
        self.assertTrue(snap["wants_food"])
        self.assertTrue(snap["can_run"])


    def test_30_sleep_countdown_is_anchored(self):
        # 倒计时必须锚在最后一条事件上：旧写法“从现在起还要睡几个小时”会让数字永远不往下走
        from datetime import datetime, timedelta

        from miluan.server import nightwatch

        updated = (datetime.now().astimezone() - timedelta(hours=1)).isoformat(timespec="seconds")
        left = nightwatch._sleep_seconds_left(95, updated)
        # 95 → 25 按睡眠恢复速率算，已经过了 1 小时，剩的跟着规则走
        total = (95 - stats_rules.FATIGUE_WAKE) / -stats_rules.STATUS_DECAY_SLEEP["fatigue"]
        self.assertAlmostEqual(left / 3600, total - 1, delta=0.02)
        self.assertIsNone(nightwatch._sleep_seconds_left(95, None))
        self.assertEqual(nightwatch._sleep_seconds_left(20, updated), 0)


    def test_31_prompt_scaffold_is_not_content(self):
        # 模型曾把提示词里的说明当内容抄回来，页面就显示“一句第一人称的念头”
        curiosity.CURIOSITY_PATH = self.tmp / "curiosity.jsonl"
        curiosity.CURIOSITY_PATH.write_text(
            json.dumps(
                {
                    "ts": "2026-12-11T20:37:18+08:00",
                    "round": 5,
                    "thought": "一句第一人称的念头",
                    "interests": [
                        {"topic": "技术名词", "query": "第一人称念头技术", "why": "为什么想追"},
                        {"topic": "向量检索", "query": "向量检索 近邻", "why": "最近总看到"},
                    ],
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        records = curiosity.read_records(0)
        self.assertEqual(records[0]["thought"], "")
        self.assertEqual(len(records[0]["interests"]), 1)
        self.assertEqual(records[0]["interests"][0]["query"], "向量检索 近邻")
        self.assertEqual(records[0]["interests"][0]["why"], "最近总看到")
        self.assertEqual(curiosity.latest()["thought"], "")

        thought, interests = curiosity._normalize(
            {"thought": "不超过四十字", "interests": [{"topic": "想弄明白的问题", "query": "搜索词", "why": "想弄明白的问题"}]},
            3,
            set(),
        )
        self.assertEqual(thought, "")
        self.assertEqual(interests, [])


    def test_32_door_only_blocks_going_out(self):
        # 门禁只管出门：锁上后觅食额度归零、应急不出门，但有屋里活照样能跑
        from miluan.core import door
        from miluan.pipeline import run_once
        from miluan.server import nightwatch

        door.DOOR_PATH = self.tmp / "door.json"
        door.DOOR_LOCK = self.tmp / "door.lock"
        state = {
            "status": {"satiety": 60, "fatigue": 10, "focus": 60},
            "personality": {},
            "pantry": 0,
            "sleeping": False,
            "fatigue_anchor": 10,
            "updated_ts": None,
        }
        only_forage = {"read_chunks": 0, "compile_pages": 0, "forage_items": 10}
        with mock.patch.object(nightwatch.config, "load_diet", return_value={"wake": {"auto": True, "idle_retry_minutes": 15}}), \
             mock.patch.object(nightwatch, "_state_now", return_value=state), \
             mock.patch.object(nightwatch, "_limits", return_value=only_forage), \
             mock.patch.object(nightwatch, "_idle_seconds", return_value=0), \
             mock.patch.object(nightwatch, "today_rounds", return_value=3), \
             mock.patch.object(nightwatch.progress_store, "peek_progress", return_value={"state": "idle"}):
            self.assertTrue(nightwatch.snapshot()["has_work"])

            door.set_locked(True)
            locked = nightwatch.snapshot()
            self.assertTrue(locked["door_locked"])
            self.assertFalse(locked["has_work"])
            self.assertFalse(locked["emergency"])
            self.assertFalse(locked["can_run"])

            # 屋里有待读任务时门禁不拦，照常能跑
            with mock.patch.object(nightwatch, "_limits", return_value={"read_chunks": 3, "compile_pages": 0, "forage_items": 10}):
                indoor = nightwatch.snapshot()
                self.assertTrue(indoor["has_work"])
                self.assertTrue(indoor["can_run"])

        # 门禁下的觅食步骤空跑，不登记任何任务
        self.assertEqual(run_once.step_forage({}, False, {}, 1)["count"], 0)
        self.assertIn("门禁", run_once.step_forage({}, False, {}, 1)["detail"])

        door.set_locked(False)
        self.assertFalse(door.locked())

    def test_33_rest_is_recorded_only_when_round_idles(self):
        from miluan.pipeline import run_once

        self.assertEqual(stats_rules.unit_deltas("rest"), {"focus": 6})
        state = {
            "status": {"satiety": 60, "fatigue": 10, "focus": 60},
            "personality": {},
            "pantry": 0,
        }
        idle_steps = [{"step": "read_diet", "detail": "x"}, {"step": "work", "detail": "没活", "count": 0}]
        with mock.patch.object(run_once.stats_rules, "load_state", return_value=state):
            run_once.record_round_stats(3, None, idle_steps, {})
        kinds = [event["kind"] for event in stats_rules.read_events()]
        self.assertEqual(kinds.count("rest"), 1)

        worked_steps = [{"step": "work", "detail": "读了两块", "count": 2, "raw": {"task_id": "t1"}}]
        with mock.patch.object(run_once.stats_rules, "load_state", return_value=state):
            run_once.record_round_stats(4, None, worked_steps, {})
        kinds = [event["kind"] for event in stats_rules.read_events()]
        self.assertEqual(kinds.count("rest"), 1)

    def test_34_starving_forage_ignores_pending_cap(self):
        # 待读满 40 条时，饿透+粮仓见底仍要能登记食物，否则永远没得吃、饱腹卡在 0
        from miluan.core import tasks, door
        from miluan.harvest import forage, filter
        from miluan.knowledge import wiki_compile
        from miluan.pipeline import run_once

        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        tasks.TASKS_PATH = self.tmp / "tasks.json"
        tasks.TASKS_LOCK = self.tmp / "tasks.lock"
        door.DOOR_PATH = self.tmp / "door.json"
        door.DOOR_LOCK = self.tmp / "door.lock"
        door.set_locked(False)

        pending = [
            {"id": f"t{i}", "stage": tasks.STAGE_QUEUED, "link": f"https://e/{i}"}
            for i in range(tasks.MAX_PENDING)
        ]
        tasks.TASKS_PATH.write_text(json.dumps({"version": 1, "tasks": pending}), encoding="utf-8")

        entries = [{"title": ch, "link": f"https://e/{ch}", "source": "s"} for ch in "abc"]
        diet = {"work": {"chunk_chars": 1500}}
        starve = {"status": {"satiety": 0, "fatigue": 75, "focus": 60}, "pantry": 0, "personality": {}}
        fed = {"status": {"satiety": 60, "fatigue": 10, "focus": 60}, "pantry": 10, "personality": {}}

        def run(state, round_no):
            with mock.patch.object(stats_rules, "load_state", return_value=state), \
                 mock.patch.object(forage, "known_links", return_value=set()), \
                 mock.patch.object(filter, "seen_links", return_value=set()), \
                 mock.patch.object(wiki_compile, "compiled_links", return_value=set()), \
                 mock.patch.object(forage, "iter_entries", return_value=iter(entries)):
                return run_once.step_forage(diet, False, {}, round_no)

        self.assertEqual(run(starve, 1)["count"], 3)  # 饿着出门：绕开待读名额
        self.assertEqual(len(tasks.load()), tasks.MAX_PENDING + 3)
        self.assertEqual(run(fed, 2)["count"], 0)  # 不饿：照旧受上限约束


if __name__ == "__main__":
    unittest.main()

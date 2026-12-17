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

# 投喂篮：路径全指到临时目录，抓标题和模型都打桩，不碰真实 runtime/，也不发网络请求
from miluan.core import stats_rules
from miluan.core import tasks as task_store
from miluan.knowledge import feeds
from miluan.knowledge import wiki_compile


class FeedBasketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.wiki = self.tmp / "wiki"
        self.wiki.mkdir()
        feeds.FEEDS_PATH = self.tmp / "feeds.json"
        feeds.FEEDS_LOCK = self.tmp / "feeds.lock"
        task_store.TASKS_PATH = self.tmp / "tasks.json"
        task_store.TASKS_LOCK = self.tmp / "tasks.lock"
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"
        self._wiki_patch = mock.patch.object(wiki_compile, "WIKI_DIR", self.wiki)
        self._wiki_patch.start()

    def tearDown(self):
        self._wiki_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _add(self, url: str, note: str = "", title: str = "长文标题"):
        with mock.patch.object(feeds.page, "fetch_html", return_value=f"<html><title>{title}</title></html>"):
            return feeds.add(url, note, 3)

    def test_add_stores_title_and_rejects_duplicates(self):
        first = self._add("https://example.com/a", "这篇讲向量库")
        self.assertTrue(first["ok"])
        self.assertEqual(first["feed"]["title"], "长文标题")
        self.assertEqual(first["feed"]["status"], feeds.STATUS_PENDING)
        self.assertEqual(first["feed"]["note"], "这篇讲向量库")

        again = self._add("https://example.com/a")
        self.assertFalse(again["ok"])
        self.assertIn("她有了", again["error"])

        self.assertFalse(self._add("ftp://example.com/x")["ok"])
        self.assertFalse(self._add("")["ok"])

    def test_bad_fetch_is_kept_as_broken_not_pending(self):
        with mock.patch.object(feeds.page, "fetch_html", side_effect=OSError("boom")):
            result = feeds.add("https://example.com/dead", "", 3)
        self.assertFalse(result["ok"])
        self.assertIn("打不开", result["error"])
        self.assertEqual(result["feed"]["status"], feeds.STATUS_BAD)
        self.assertEqual(feeds.pending(), [])

    def test_pending_basket_is_capped(self):
        for index in range(feeds.MAX_PENDING):
            self.assertTrue(self._add(f"https://example.com/{index}")["ok"])
        overflow = self._add("https://example.com/overflow")
        self.assertFalse(overflow["ok"])
        self.assertIn("没动", overflow["error"])

    def test_mark_appends_trail(self):
        feed = self._add("https://example.com/a")["feed"]
        feeds.mark(feed["id"], None, round_no=3, action="held", note="先看看", held_round=3)
        saved = feeds.get(feed["id"])
        self.assertEqual(saved["status"], feeds.STATUS_PENDING)
        self.assertEqual(saved["held_round"], 3)
        self.assertEqual(saved["trail"][-1]["action"], "held")
        self.assertEqual(saved["trail"][-1]["note"], "先看看")

    def test_force_register_bypasses_pending_cap(self):
        task_store.TASKS_PATH.write_text(
            json.dumps(
                {
                    "version": 1,
                    "tasks": [
                        {"id": f"t{i}", "link": f"https://old/{i}", "stage": task_store.STAGE_QUEUED}
                        for i in range(task_store.MAX_PENDING)
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        entry = {"title": "投喂", "link": "https://example.com/fed", "source": "养育人投喂"}
        self.assertEqual(task_store.register_entries([entry]), [])
        fresh = task_store.register_entries([entry], force=True, feed_id="f_1")
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0]["feed_id"], "f_1")
        self.assertEqual(fresh[0]["origin"], "keeper")


class FeedStatsTests(unittest.TestCase):
    def test_feed_events_move_the_right_numbers(self):
        taste = stats_rules.unit_deltas("feed_taste")
        self.assertEqual(taste.get("pantry"), stats_rules.PANTRY_PER_FORAGE)
        self.assertEqual(taste.get("curiosity"), 1)
        self.assertNotIn("fatigue", taste)
        self.assertEqual(stats_rules.unit_deltas("feed_like"), {"openness": 1})
        self.assertEqual(stats_rules.unit_deltas("feed_dislike"), {"caution": 1})
        self.assertEqual(stats_rules.unit_deltas("feed_refuse"), {"stubbornness": 1})


class FeedStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.wiki = self.tmp / "wiki"
        self.wiki.mkdir()
        feeds.FEEDS_PATH = self.tmp / "feeds.json"
        feeds.FEEDS_LOCK = self.tmp / "feeds.lock"
        task_store.TASKS_PATH = self.tmp / "tasks.json"
        task_store.TASKS_LOCK = self.tmp / "tasks.lock"
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"
        self._wiki_patch = mock.patch.object(wiki_compile, "WIKI_DIR", self.wiki)
        self._wiki_patch.start()
        with mock.patch.object(feeds.page, "fetch_html", return_value="<title>投喂文章</title>"):
            self.feed = feeds.add("https://example.com/a", "", 3)["feed"]

    def tearDown(self):
        self._wiki_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _state(self, satiety=40, fatigue=10, focus=60, curiosity=50, caution=50, stubborn=50):
        return {
            "status": {"satiety": satiety, "fatigue": fatigue, "focus": focus},
            "personality": {
                "curiosity": curiosity,
                "caution": caution,
                "openness": 50,
                "stubbornness": stubborn,
            },
            "pantry": 0,
        }

    def _step(self, state, round_no=5):
        from miluan.pipeline import run_once

        with mock.patch.object(run_once.stats_rules, "load_state", return_value=state):
            return run_once.step_feed({}, False, {}, round_no)

    def test_tired_or_not_hungry_leaves_food_alone(self):
        tired = self._step(self._state(fatigue=75))
        self.assertEqual(tired["count"], 0)
        self.assertIn("累了", tired["detail"])
        self.assertEqual(feeds.get(self.feed["id"])["status"], feeds.STATUS_PENDING)

        full = self._step(self._state(satiety=80, curiosity=40))
        self.assertEqual(full["count"], 0)
        self.assertEqual(stats_rules.read_events(), [])

    def test_takes_food_and_registers_task_with_pantry(self):
        result = self._step(self._state(satiety=40))
        self.assertEqual(result["count"], 1)
        saved = feeds.get(self.feed["id"])
        self.assertEqual(saved["status"], feeds.STATUS_TAKEN)
        task = task_store.load()[0]
        self.assertEqual(task["feed_id"], self.feed["id"])
        state = stats_rules.project(stats_rules.read_events())
        self.assertEqual(state["pantry"], stats_rules.PANTRY_PER_FORAGE)
        self.assertEqual(state["personality"]["curiosity"], 51)

    def test_cautious_holds_once_then_takes(self):
        state = self._state(caution=75)
        first = self._step(state)
        self.assertEqual(first["count"], 0)
        self.assertEqual(feeds.get(self.feed["id"])["status"], feeds.STATUS_PENDING)
        second = self._step(state)
        self.assertEqual(second["count"], 1)
        self.assertEqual(feeds.get(self.feed["id"])["status"], feeds.STATUS_TAKEN)

    def test_stubborn_refuses_vague_feed(self):
        result = self._step(self._state(stubborn=85))
        self.assertEqual(result["count"], 0)
        self.assertIn("没碰", result["detail"])
        self.assertEqual(feeds.get(self.feed["id"])["status"], feeds.STATUS_REFUSED)
        self.assertEqual(task_store.load(), [])
        kinds = [event["kind"] for event in stats_rules.read_events()]
        self.assertIn("feed_refuse", kinds)


class FeedCommentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.wiki = self.tmp / "wiki"
        self.wiki.mkdir()
        feeds.FEEDS_PATH = self.tmp / "feeds.json"
        feeds.FEEDS_LOCK = self.tmp / "feeds.lock"
        task_store.TASKS_PATH = self.tmp / "tasks.json"
        task_store.TASKS_LOCK = self.tmp / "tasks.lock"
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"
        self._wiki_patch = mock.patch.object(wiki_compile, "WIKI_DIR", self.wiki)
        self._wiki_patch.start()

    def tearDown(self):
        self._wiki_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_comment_and_like_are_one_call(self):
        with mock.patch.object(feeds.page, "fetch_html", return_value="<title>向量库</title>"):
            feed = feeds.add("https://example.com/a", "一起看看", 3)["feed"]
        feeds.mark(feed["id"], feeds.STATUS_TAKEN, task_id="t1")
        task_store.TASKS_PATH.write_text(
            json.dumps(
                {
                    "version": 1,
                    "tasks": [
                        {"id": "t1", "link": "https://example.com/a", "stage": task_store.STAGE_READY, "feed_id": feed["id"]}
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        reply = '{"comment": "前半清楚，后面全是公式，跳过。", "like": false}'
        with mock.patch.object(feeds.page, "read_all", return_value="正文正文"), \
             mock.patch.object(feeds.llm_pool, "chat", return_value=reply) as chat, \
             mock.patch.object(feeds.chat_memory.paths, "CHAT_PATH", self.tmp / "chat.jsonl"), \
             mock.patch.object(feeds.chat_memory.paths, "CHAT_ARCHIVE_PATH", self.tmp / "chat_archive.jsonl"), \
             mock.patch.object(feeds.chat_memory, "CHAT_LOCK", self.tmp / "chat.lock"):
            comment = feeds.comment_on(feed["id"], "t1", 8)
            rows = feeds.chat_memory.read_all()
        self.assertEqual(comment, "前半清楚，后面全是公式，跳过。")
        self.assertEqual(len(chat.call_args_list), 1)
        self.assertEqual(rows[-1]["role"], "assistant")
        self.assertEqual(rows[-1]["content"], comment)
        saved = feeds.get(feed["id"])
        self.assertEqual(saved["status"], feeds.STATUS_DONE)
        self.assertFalse(saved["like"])
        kinds = [event["kind"] for event in stats_rules.read_events()]
        self.assertIn("feed_dislike", kinds)


if __name__ == "__main__":
    unittest.main()

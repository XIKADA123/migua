from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

AFTER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AFTER))

# 不碰真实 runtime/：路径全指到临时目录，跑完即删；python -m unittest discover -s tests -v
from miluan.core import activity
from miluan.core import activity_io
from miluan.output import report
from miluan.core import stats_rules


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=str(AFTER)))
        activity_io.ACTIVITY_PATH = self.tmp / "activity.jsonl"
        activity_io.CURRENT_PATH = self.tmp / "current_round.json"
        activity_io.ACTIVITY_LOCK = self.tmp / "activity.lock"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_lifecycle_records_short_term_memory(self):
        activity.begin_round(3, True, {"forage_depth": "shallow"})
        activity.step_start("forage", "深度 shallow")
        activity.step_done(
            "forage",
            {
                "detail": "抓到 2 条",
                "count": 2,
                "samples": [
                    {"title": "第一条", "source": "少数派", "link": "https://a.example/1"},
                    {"title": "第二条", "source": "HN", "link": "https://a.example/2"},
                ],
            },
        )
        activity.end_round(partial=False)

        current = activity.current_snapshot()
        self.assertEqual(current["round"], 3)
        self.assertEqual(current["status"], "done")
        self.assertTrue(current["dry_run"])
        self.assertEqual(current["current_step"], None)
        self.assertEqual(len(current["learned"]), 2)
        self.assertIsNotNone(current["elapsed_seconds"])

        recent = activity.recent(5)
        self.assertEqual(recent["total"], 1)
        record = recent["rounds"][0]
        self.assertEqual(record["steps"][0]["status"], "done")
        self.assertEqual(record["steps"][0]["data"]["count"], 2)
        self.assertEqual(record["learned"][0]["title"], "第一条")

    def test_torn_last_line_is_ignored(self):
        good = {
            "ts": "2026-12-06T10:00:00+08:00",
            "round": 1,
            "dry_run": True,
            "event": "round_start",
            "detail": "第 1 轮开始",
        }
        activity_io.ACTIVITY_PATH.write_text(
            json.dumps(good, ensure_ascii=False) + "\n" + '{"round": 2, "event": ',
            encoding="utf-8",
        )
        recent = activity.recent(5)
        self.assertEqual(recent["total"], 1)
        self.assertEqual(recent["rounds"][0]["round"], 1)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=str(AFTER)))
        self.reports = self.tmp / "reports"
        self.wiki = self.tmp / "wiki"
        self.wiki.mkdir()
        report.REPORTS_DIR = self.reports
        report.WIKI_DIR = self.wiki
        stats_rules.STATE_PATH = self.tmp / "state.json"
        stats_rules.EVENTS_PATH = self.tmp / "events.jsonl"
        stats_rules.MILESTONES_PATH = self.tmp / "milestones.json"
        stats_rules.STATE_LOCK = self.tmp / "state.lock"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_partial_round_is_written_but_not_counted(self):
        summary = {
            "steps": [
                {"step": "forage", "detail": "抓到 3 条", "count": 3},
                {"step": "filter", "raw": {"candidates": 5, "job_id": "job-1"}},
                {"step": "compile", "raw": {"compiled": 2}},
            ],
            "batch_fetch": {"kept": 2},
            "decision": {"forage_depth": "shallow", "should_reflect": False},
            "decision_fallback": False,
        }
        path = report.write_report(summary, 7, partial=True)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["rounds"][0]["round"], 7)
        self.assertTrue(data["rounds"][0]["partial"])
        self.assertEqual(data["rounds"][0]["forage_entries"], 3)
        self.assertEqual(data["totals"]["rounds"], 0)
        self.assertEqual(data["totals"]["partial_rounds"], 1)


if __name__ == "__main__":
    unittest.main()

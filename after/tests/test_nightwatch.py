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

from miluan.server import nightwatch


def _ago(hours: float) -> str:
    return (datetime.now().astimezone() - timedelta(hours=hours)).isoformat(timespec="seconds")


def _state_ok() -> dict:
    return {
        "status": {"satiety": 70, "fatigue": 30, "focus": 60},
        "personality": {"curiosity": 60, "caution": 50, "openness": 50, "stubbornness": 50},
        "pantry": 0,
        "sleeping": False,
        "fatigue_anchor": 30,
        "updated_ts": _ago(0.1),
    }


class _FakeProc:
    pid = 4321

    def __init__(self, *args, **kwargs):
        pass

    def poll(self):
        return None


class SpawnTests(unittest.TestCase):
    def setUp(self):
        # spawn 会把子进程记在模块级 _proc 上，测完必须还原，否则后面的 snapshot 全被判定“正忙”
        self._saved = nightwatch._proc

    def tearDown(self):
        nightwatch._proc = self._saved

    def test_spawn_needs_paths(self):
        # 回归：spawn 里用到 paths.ROOT，漏 import 会让守夜每 15 秒抛 NameError 被吞掉，
        # 表现就是“一直沉睡、从不自动开轮”
        with mock.patch.object(nightwatch.progress_store, "peek_progress", return_value={}), \
                mock.patch.object(nightwatch.subprocess, "Popen", _FakeProc):
            result = nightwatch.spawn()
        self.assertTrue(result.get("started"))
        self.assertEqual(result.get("pid"), _FakeProc.pid)

    def test_spawn_blocked_while_busy(self):
        # 活着的 BUSY 有心跳（write_progress_unlocked 会写 updated_ts）
        alive = {"state": "BUSY", "updated_ts": nightwatch.progress_store.now_iso()}
        with mock.patch.object(nightwatch.progress_store, "peek_progress", return_value=alive):
            result = nightwatch.spawn()
        self.assertFalse(result.get("started"))

    def test_stale_busy_does_not_block_spawn(self):
        # 上一轮被强杀：BUSY 但没心跳、没当前步骤 → 判为残影，放行下一轮
        stale = {"state": "BUSY", "current_step": None}
        with mock.patch.object(nightwatch.progress_store, "peek_progress", return_value=stale), \
                mock.patch.object(nightwatch.subprocess, "Popen", _FakeProc):
            result = nightwatch.spawn()
        self.assertTrue(result.get("started"))

    def test_stale_busy_mid_step_does_not_block_spawn(self):
        # 回归：步骤跑到一半进程被杀，current_step 会留在文件里。
        # 旧逻辑“有当前步骤就不算残影”会让 BUSY 永久挂着，守夜和手动推进都起不来。
        stale = {"state": "BUSY", "current_step": "compile", "updated_ts": _ago(2)}
        with mock.patch.object(nightwatch.progress_store, "peek_progress", return_value=stale), \
                mock.patch.object(nightwatch.subprocess, "Popen", _FakeProc):
            result = nightwatch.spawn()
        self.assertTrue(result.get("started"))

    def test_fresh_busy_mid_step_blocks_spawn(self):
        # 步骤正在跑（心跳新鲜，只是步骤期间不刷新）：不能当成残影，另起一轮会抢锁
        alive = {"state": "BUSY", "current_step": "compile", "updated_ts": _ago(0.01)}
        with mock.patch.object(nightwatch.progress_store, "peek_progress", return_value=alive):
            result = nightwatch.spawn()
        self.assertFalse(result.get("started"))

    def test_snapshot_recovers_killed_round(self):
        # 残影 BUSY 下快照要放行，否则望气页永远显示“正在跑这一轮”
        stale = {"state": "BUSY", "current_step": "work", "updated_ts": _ago(2)}
        with mock.patch.object(nightwatch, "_state_now", return_value=_state_ok()), \
                mock.patch.object(nightwatch.progress_store, "peek_progress", return_value=stale), \
                mock.patch.object(nightwatch, "_last_round", return_value={}), \
                mock.patch.object(nightwatch.door, "locked", return_value=False):
            snap = nightwatch.snapshot()
        self.assertFalse(snap["busy"])
        self.assertTrue(snap["can_run"])


class TickTests(unittest.TestCase):
    def setUp(self):
        self._saved = nightwatch._proc

    def tearDown(self):
        nightwatch._proc = self._saved

    def test_auto_off_does_not_spawn(self):
        # wake.auto: false 是“只手动推进”，守夜不能自作主张开轮
        snap = {"auto": False, "can_run": True}
        with mock.patch.object(nightwatch, "snapshot", return_value=snap), \
                mock.patch.object(nightwatch, "_release_stale_busy", return_value=False), \
                mock.patch.object(nightwatch.subprocess, "Popen", mock.MagicMock()) as popen:
            nightwatch.tick()
        popen.assert_not_called()

    def test_auto_on_spawns_when_due(self):
        snap = {"auto": True, "can_run": True}
        with mock.patch.object(nightwatch, "snapshot", return_value=snap), \
                mock.patch.object(nightwatch, "_release_stale_busy", return_value=False), \
                mock.patch.object(nightwatch.progress_store, "peek_progress", return_value={}), \
                mock.patch.object(nightwatch.subprocess, "Popen", _FakeProc):
            nightwatch.tick()
        self.assertTrue(nightwatch.running())


class StaleRepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._path = nightwatch.progress_store.PROGRESS_PATH
        self._lock = nightwatch.progress_store.PROGRESS_LOCK

    def tearDown(self):
        nightwatch.progress_store.PROGRESS_PATH = self._path
        nightwatch.progress_store.PROGRESS_LOCK = self._lock
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, payload: dict) -> Path:
        path = self.tmp / "progress.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        nightwatch.progress_store.PROGRESS_PATH = path
        nightwatch.progress_store.PROGRESS_LOCK = self.tmp / "progress.lock"
        return path

    def test_releases_killed_round(self):
        # 步骤中途被杀：progress 里留着 BUSY + current_step，守夜要能把它改判回沉睡
        path = self._write({"state": "BUSY", "round": 9, "current_step": "compile", "updated_ts": _ago(2)})
        self.assertTrue(nightwatch._release_stale_busy())
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["state"], "SLEEPING")
        self.assertIsNone(saved["current_step"])

    def test_keeps_live_round(self):
        # 心跳新鲜的 BUSY 是真正在跑，不能碰
        self._write({"state": "BUSY", "round": 9, "current_step": "work", "updated_ts": _ago(0.01)})
        self.assertFalse(nightwatch._release_stale_busy())


if __name__ == "__main__":
    unittest.main()

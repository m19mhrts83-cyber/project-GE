#!/usr/bin/env python3
"""オプチャ週1巡回（scripts/jarvis_openchat_thread_rotation.py）と夜の点検 N8 のテスト（LINE 不要）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import jarvis_night_precheck_openchat as oc  # noqa: E402
import jarvis_openchat_thread_rotation as rot  # noqa: E402

NOW = datetime(2026, 12, 13, 4, 0, tzinfo=timezone.utc)


def _iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def _routes(n_threads: int, rid: str = "r1", chat: str = "mchat") -> list[dict]:
    return [{"id": rid, "square_chat_mid": chat, "include_threads": True,
             "thread_mids": [f"t{i:03d}" for i in range(n_threads)]}]


def _key(mid: str, chat: str = "mchat") -> str:
    return f"{chat}::thread::{mid}"


class EligibleTest(unittest.TestCase):
    def test_excludes_closed_deleted_and_recently_notified(self):
        routes = _routes(4)
        streams = {
            _key("t000"): {"health": {"status": "deleted"}},
            _key("t001"): {"health": {"status": "closed"}},
            _key("t002"): {"health": {"status": "ok", "last_ok_at": _iso(50)}},
        }
        active = {"routes": {"r1": {"t003": _iso(1)}}}  # 毎日の回が取る
        got = rot.eligible_threads(routes, streams, active, NOW)
        self.assertEqual([g["thread_mid"] for g in got], ["t002"])

    def test_old_notification_is_not_excluded(self):
        active = {"routes": {"r1": {"t000": _iso(5)}}}  # 3日より前の通知は毎日の回の対象外
        got = rot.eligible_threads(_routes(1), {}, active, NOW)
        self.assertEqual(len(got), 1)

    def test_route_without_threads_flag_skipped(self):
        routes = _routes(2)
        routes[0]["include_threads"] = False
        self.assertEqual(rot.eligible_threads(routes, {}, {}, NOW), [])


class PlanTest(unittest.TestCase):
    def test_limit_and_oldest_first_and_newer_registration_first(self):
        items = rot.eligible_threads(_routes(10), {}, {}, NOW)
        visits = {_key("t009"): {"last_visit_at": _iso(1)}, _key("t000"): {"last_visit_at": _iso(20)}}
        plan = rot.plan_batch(items, visits, NOW, 4)
        mids = [b["thread_mid"] for b in plan["batch"]]
        self.assertEqual(len(mids), 4)
        # 未巡回が先、その中は新しく登録された（YAML の後ろ）順
        self.assertEqual(mids, ["t008", "t007", "t006", "t005"])
        self.assertNotIn("t009", mids)

    def test_rotation_covers_everything_then_wraps(self):
        items = rot.eligible_threads(_routes(7), {}, {}, NOW)
        visits: dict = {}
        seen: list[str] = []
        t = NOW
        for _ in range(3):
            plan = rot.plan_batch(items, visits, t, 3)
            per = {b["stream_key"]: {"result": "ok", "appended": 0} for b in plan["batch"]}
            rot.apply_results(visits, plan["batch"], per, t)
            seen += [b["thread_mid"] for b in plan["batch"]]
            t += timedelta(days=7)
        self.assertEqual(len(set(seen[:7])), 7)  # 3回で全部を一度は回る
        self.assertEqual(plan["cycle_days"], 21)

    def test_active_threads_get_slots_and_cycle_days(self):
        routes = _routes(30)
        streams = {_key(f"t{i:03d}"): {"health": {"status": "ok", "last_ok_at": _iso(10)}} for i in range(6)}
        items = rot.eligible_threads(routes, streams, {}, NOW)
        plan = rot.plan_batch(items, {}, NOW, 8)
        self.assertEqual(plan["active_total"], 6)
        # 目標21日＝3回で一巡できる分（6/3=2本）だけ優先枠
        self.assertEqual(plan["active_slots"], 2)
        self.assertEqual(plan["cycle_days_active"], 21)
        self.assertEqual(plan["cycle_days_quiet"], 28)  # 24本を6本ずつ
        self.assertEqual(plan["cycle_days"], 28)
        self.assertFalse(plan["cycle_within_target"])
        self.assertTrue(plan["cycle_within_retention"])
        self.assertEqual(plan["per_run_for_target"], 10)

    def test_rotation_visit_does_not_count_as_activity(self):
        item = {"stream_key": "k", "last_ok_at": _iso(2)}
        self.assertFalse(rot.is_active(item, {"last_visit_at": _iso(2)}, NOW))
        self.assertTrue(rot.is_active(item, {"last_visit_at": _iso(9)}, NOW))
        self.assertTrue(rot.is_active({"stream_key": "k"}, {"last_new_at": _iso(9)}, NOW))
        self.assertFalse(rot.is_active({"stream_key": "k", "last_ok_at": _iso(60)}, None, NOW))

    def test_zero_limit_has_no_cycle(self):
        items = rot.eligible_threads(_routes(3), {}, {}, NOW)
        plan = rot.plan_batch(items, {}, NOW, 0)
        self.assertEqual(plan["batch"], [])
        self.assertIsNone(plan["cycle_days"])
        self.assertFalse(plan["cycle_within_retention"])


class ApplyResultsTest(unittest.TestCase):
    def test_counts_found_replies_and_keeps_skipped_unvisited(self):
        items = rot.eligible_threads(_routes(4), {}, {}, NOW)
        visits: dict = {}
        per = {
            items[0]["stream_key"]: {"result": "ok", "appended": 3},
            items[1]["stream_key"]: {"result": "error", "appended": 0},
            items[2]["stream_key"]: {"result": "skipped", "appended": 0},
        }
        c = rot.apply_results(visits, items, per, NOW)
        self.assertEqual(c, {"ok": 1, "error": 1, "skipped": 1, "not_reached": 1, "appended": 3,
                             "threads_with_new": 1})
        self.assertEqual(visits[items[0]["stream_key"]]["found_total"], 3)
        self.assertIn("last_new_at", visits[items[0]["stream_key"]])
        self.assertEqual(visits[items[1]["stream_key"]]["error_streak"], 1)
        self.assertNotIn("last_visit_at", visits[items[2]["stream_key"]])
        self.assertNotIn("last_visit_at", visits[items[3]["stream_key"]])
        self.assertIsNone(rot.oldest_visit_days(items, visits, NOW))


class BatchFileTest(unittest.TestCase):
    def test_payload_is_readable_by_existing_sync_tool(self):
        items = rot.eligible_threads(_routes(2) + _routes(1, rid="r2", chat="m2"), {}, {}, NOW)
        payload = rot.batch_file_payload(items, datetime.now(timezone.utc))
        self.assertEqual(set(payload["routes"]), {"r1", "r2"})
        sys.path.insert(0, str(ROOT / "line_unofficial_poc"))
        try:
            import chrline_open_chat_to_md as to_md
        except Exception as e:  # CHRLINE 依存が無い環境
            self.skipTest(f"chrline import 不可: {e}")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "batch.json"
            p.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(to_md._load_active_threads(p), {"r1": {"t000", "t001"}, "r2": {"t000"}})


class SyncToolFlagsTest(unittest.TestCase):
    """既存の取得道具に足した2つの印（既定の動きは変えない）。"""

    def setUp(self):
        self.src = (ROOT / "line_unofficial_poc" / "chrline_open_chat_to_md.py").read_text(encoding="utf-8")

    def test_401_reset_is_skipped_only_with_flag(self):
        self.assertIn('"--keep-tokens-on-401"', self.src)
        self.assertIn("and not args.keep_tokens_on_401", self.src)

    def test_route_health_skipped_only_with_flag(self):
        self.assertIn('"--no-route-health"', self.src)
        self.assertIn("and not args.no_route_health:", self.src)

    def test_stats_json_written(self):
        self.assertIn('"--stats-json"', self.src)
        sys.path.insert(0, str(ROOT / "line_unofficial_poc"))
        try:
            import chrline_open_chat_to_md as to_md
        except Exception as e:
            self.skipTest(f"chrline import 不可: {e}")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            st = to_md.ThreadSyncStats(total=2, ok=1, appended=4)
            to_md._write_stats_json(p, st, 4, {"k": {"result": "ok", "appended": 4}}, dry_run=False)
            v = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(v["thread"]["appended"], 4)
            self.assertEqual(v["per_thread"]["k"]["result"], "ok")
            args = to_md.build_arg_parser().parse_args(["--keep-tokens-on-401", "--stats-json", str(p)])
            self.assertTrue(args.keep_tokens_on_401)

    def test_rotation_never_resets_sync_position(self):
        src = (ROOT / "scripts" / "jarvis_openchat_thread_rotation.py").read_text(encoding="utf-8")
        for bad in ('"--init"', '"--reset-continuation"', '"--allow-qr-login"', '"--register-active-threads"',
                    '"--heal-degraded-threads"'):
            self.assertNotIn(bad, src)
        self.assertIn('"--keep-tokens-on-401"', src)
        self.assertIn('"--no-route-health"', src)


class MainGuardsTest(unittest.TestCase):
    """LINE に触る前に止まる場面（ロック・再ログイン印・Mac版LINE）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.patches = [
            mock.patch.object(rot, "OPS_STATE", d),
            mock.patch.object(rot, "LOCK_FILE", d / "daily.lock"),
            mock.patch.object(rot, "ROTATION_STATE", d / "state.json"),
            mock.patch.object(rot, "ROTATION_HEALTH", d / "health.json"),
            mock.patch.object(rot, "ROTATION_HISTORY", d / "history.jsonl"),
            mock.patch.object(rot, "HOME", d),
        ]
        for p in self.patches:
            p.start()
        self.dir = d
        self.repo = d / "repo"
        (self.repo / "line_unofficial_poc" / ".line_auth").mkdir(parents=True)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def health(self) -> dict:
        return json.loads((self.dir / "health.json").read_text(encoding="utf-8"))

    def test_relogin_marker_stops_without_touching_line(self):
        (self.repo / "line_unofficial_poc" / ".line_auth" / "WATCH_RESUME_FAILED.txt").write_text("x")
        with mock.patch.object(rot, "run_bounded") as run, mock.patch.object(rot, "mac_line_running") as mac:
            rc = rot.main(["--repo-root", str(self.repo)])
        self.assertEqual(rc, 3)
        run.assert_not_called()
        mac.assert_not_called()
        h = self.health()
        self.assertEqual((h["state"], h["reason"]), ("stopped", "relogin_required"))

    def test_lock_held_by_daily_run_skips(self):
        import fcntl
        with (self.dir / "daily.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with mock.patch.object(rot, "run_bounded") as run:
                rc = rot.main(["--repo-root", str(self.repo)])
        self.assertEqual(rc, 75)
        run.assert_not_called()
        self.assertEqual(self.health()["reason"], "daily_run_in_progress")

    def test_mac_line_running_blocks(self):
        with mock.patch.object(rot, "mac_line_running", return_value=True), \
                mock.patch.object(rot, "run_bounded") as run:
            rc = rot.main(["--repo-root", str(self.repo)])
        self.assertEqual(rc, 75)
        run.assert_not_called()

    def test_unreadable_state_is_failure_not_empty(self):
        (self.repo / "line_unofficial_poc" / "open_chat_routes.yaml").write_text("routes: []\n")
        with mock.patch.object(rot, "mac_line_running", return_value=False), \
                mock.patch.object(rot, "run_bounded") as run:
            rc = rot.main(["--repo-root", str(self.repo)])
        self.assertEqual(rc, 1)
        run.assert_not_called()
        self.assertTrue(self.health()["reason"].startswith("plan_unreadable"))

    def test_success_keeps_last_success_across_skips(self):
        rot.record({"state": "done", "appended": 2}, NOW)
        rot.record({"state": "skipped", "reason": "daily_run_in_progress"}, NOW + timedelta(days=7))
        h = self.health()
        self.assertEqual(h["last_success_at"], NOW.isoformat())
        self.assertEqual(h["found_total_all_runs"], 2)


class NightCheckN8Test(unittest.TestCase):
    now = datetime(2026, 12, 20, 21, 10, tzinfo=oc.JST)

    def h(self, **kw) -> dict:
        base = {"state": "done", "last_success_at": (self.now - timedelta(days=2)).isoformat(),
                "cycle_days": 21, "cycle_days_active": 21, "appended": 3, "threads_with_new": 2, "ok": 150}
        base.update(kw)
        return base

    def test_missing_record_is_yellow(self):
        ab, info = oc.check_n8(None, self.now, True)
        self.assertEqual(ab, [])
        self.assertIn("黄", info[0])

    def test_done_reports_found_count(self):
        ab, info = oc.check_n8(self.h(), self.now, True)
        self.assertEqual(ab, [])
        self.assertTrue(any("返信3件" in x for x in info))

    def test_failed_and_stopped_are_red(self):
        self.assertTrue(oc.check_n8(self.h(state="failed", reason="rc_1"), self.now, True)[0])
        self.assertTrue(oc.check_n8(self.h(state="stopped", reason="relogin_required"), self.now, True)[0])
        self.assertTrue(oc.check_n8(self.h(requires_attention="watch_resume_failed"), self.now, True)[0])

    def test_long_no_success(self):
        old = (self.now - timedelta(days=rot.NIGHT_RED_DAYS)).isoformat()
        self.assertTrue(oc.check_n8(self.h(last_success_at=old), self.now, True)[0])
        mid = (self.now - timedelta(days=rot.NIGHT_YELLOW_DAYS)).isoformat()
        ab, info = oc.check_n8(self.h(last_success_at=mid), self.now, True)
        self.assertEqual(ab, [])
        self.assertTrue(any("黄" in x for x in info))

    def test_cycle_over_retention_is_yellow(self):
        ab, info = oc.check_n8(self.h(cycle_days=210), self.now, True)
        self.assertEqual(ab, [])
        self.assertTrue(any("一巡が210日" in x for x in info))

    def test_past_date_mode_skips(self):
        self.assertEqual(oc.check_n8(self.h(state="failed"), self.now, False)[0], [])


if __name__ == "__main__":
    unittest.main()

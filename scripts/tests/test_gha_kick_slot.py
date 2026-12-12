"""定刻キック／_kick-guard の「その枠は実行済みか」判定（gh は呼ばない）。

2026-12-08: 前日枠の遅延便を当日分と数えて起こし損ねる（12/2 昼・12/3 朝）、
8 時間を過ぎて着いた遅延便が同じ枠をもう一度走らせる、の 2 つの直し。
"""
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gha_kick_slot as s  # noqa: E402
import jarvis_gha_precise_kick as k  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
UTC = timezone.utc
M = "Partner Gmail → OneDrive MD (Graph)"


def u(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def view(event, main="success", status="completed", conclusion="success", marker=None, marker_status="completed"):
    jobs = [{"name": "guard / check", "conclusion": "success", "status": "completed", "steps": []}]
    if main is not None:
        steps = [{"name": "x", "conclusion": "success", "status": "completed"}]
        if marker is not None:
            steps.append({"name": M, "conclusion": marker, "status": marker_status})
        jobs.append({"name": "post", "conclusion": main, "status": "completed" if main else "in_progress", "steps": steps})
    return {"event": event, "status": status, "conclusion": conclusion, "jobs": jobs}


class LastFire(unittest.TestCase):
    def test_daily_same_day(self):
        self.assertEqual(s.last_fire("30 3 * * 1-5", u("2026-12-02T04:00:00")), u("2026-12-02T03:30:00"))

    def test_delayed_run_maps_to_previous_day(self):
        # 12/2 06:50 JST（= 12/1 21:50 UTC）に着いた mail-action は 12/1 12:30 JST の枠
        self.assertEqual(s.last_fire("30 3 * * 1-5", u("2026-12-01T21:50:00")), u("2026-12-01T03:30:00"))

    def test_weekday_cron_over_weekend(self):
        # 土曜に着いた平日 cron は金曜の枠
        self.assertEqual(s.last_fire("5 7 * * 1-5", u("2026-12-05T10:00:00")), u("2026-12-04T07:05:00"))

    def test_step_and_list(self):
        self.assertEqual(s.last_fire("0 0-12/2 * * *", u("2026-12-03T05:10:00")), u("2026-12-03T04:00:00"))
        self.assertEqual(s.last_fire("0 20 * * *", u("2026-12-02T15:57:00")), u("2026-12-01T20:00:00"))
        self.assertEqual(s.last_fire("15,45 * * * *", u("2026-12-03T05:10:00")), u("2026-12-03T04:45:00"))

    def test_sunday_as_7(self):
        self.assertEqual(s.last_fire("0 1 * * 7", u("2026-12-08T00:00:00")), u("2026-12-06T01:00:00"))


class RunState(unittest.TestCase):
    def test_dispatch_counts(self):
        self.assertEqual(s.run_state(view("workflow_dispatch")), s.SERVED)
        self.assertEqual(s.run_state(view("workflow_dispatch", main=None, status="queued", conclusion="")), s.SERVED)

    def test_failed_dispatch_only_for_guard(self):
        v = view("workflow_dispatch", main="failure", conclusion="failure")
        self.assertEqual(s.run_state(v), s.SERVED)  # キック側: 起こし直さない
        self.assertEqual(s.run_state(v, count_failed_dispatch=False), s.NONE)  # guard 側: schedule を保険に残す

    def test_schedule_ran(self):
        self.assertEqual(s.run_state(view("schedule")), s.SERVED)

    def test_schedule_guard_skipped(self):
        self.assertEqual(s.run_state(view("schedule", main="skipped")), s.NONE)

    def test_schedule_waiting_for_guard(self):
        v = {"event": "schedule", "status": "in_progress", "conclusion": "",
             "jobs": [{"name": "guard / check", "conclusion": "", "status": "in_progress"}]}
        self.assertEqual(s.run_state(v), s.PENDING)

    def test_marker_daytime_not_counted(self):
        self.assertEqual(s.run_state(view("schedule", marker="skipped"), M), s.NONE)
        self.assertEqual(s.run_state(view("workflow_dispatch", marker="skipped"), M), s.NONE)

    def test_marker_main(self):
        self.assertEqual(s.run_state(view("schedule", marker="success"), M), s.SERVED)
        self.assertEqual(s.run_state(view("schedule", marker="", status="in_progress", conclusion="",
                                          marker_status="in_progress"), M), s.SERVED)

    def test_marker_unreached_schedule_pending(self):
        v = view("schedule", main="", status="in_progress", conclusion="", marker="", marker_status="pending")
        self.assertEqual(s.run_state(v, M), s.PENDING)

    def test_marker_unreached_dispatch_counted(self):
        v = view("workflow_dispatch", main="", status="in_progress", conclusion="", marker="", marker_status="pending")
        self.assertEqual(s.run_state(v, M), s.SERVED)


class SlotStatus(unittest.TestCase):
    def _st(self, runs, views, slot, **kw):
        return s.slot_status(runs, slot, lambda rid: views.get(rid), **kw)

    def test_previous_slot_late_run_not_counted(self):
        # 12/2 の昼: 0 時以降に前日枠の遅延便（06:50 JST）だけ → 未実行（以前は実行済みと数えた）
        runs = [{"databaseId": 1, "event": "schedule", "createdAt": "2026-12-01T21:50:00Z"}]
        self.assertEqual(self._st(runs, {1: view("schedule")}, u("2026-12-02T03:30:00")), s.NONE)

    def test_triage_12_03(self):
        # 12/3 朝: 00:57（前日本便の遅延）と 04:00（日中便）→ 05:00 枠は未実行
        runs = [{"databaseId": 2, "event": "schedule", "createdAt": "2026-12-02T19:00:00Z"},
                {"databaseId": 1, "event": "schedule", "createdAt": "2026-12-02T15:57:00Z"}]
        views = {1: view("schedule", marker="success"), 2: view("schedule", marker="skipped")}
        self.assertEqual(self._st(runs, views, u("2026-12-02T20:00:00"), marker_step=M), s.NONE)

    def test_dispatch_after_slot_counts(self):
        runs = [{"databaseId": 3, "event": "workflow_dispatch", "createdAt": "2026-12-01T03:37:00Z"}]
        self.assertEqual(self._st(runs, {3: view("workflow_dispatch")}, u("2026-12-01T03:30:00")), s.SERVED)

    def test_guard_late_schedule_skipped_even_after_8h(self):
        # 12/2 06:50 JST の遅延便の guard: 枠 12/1 12:30 以降に dispatch(12:37) → skip（以前は 8h 超で通した）
        runs = [{"databaseId": 9, "event": "schedule", "createdAt": "2026-12-01T21:50:00Z"},
                {"databaseId": 3, "event": "workflow_dispatch", "createdAt": "2026-12-01T03:37:00Z"}]
        slot = s.last_fire("30 3 * * 1-5", u("2026-12-01T21:50:00"))
        st = self._st(runs, {3: view("workflow_dispatch")}, slot, exclude_id=9, count_failed_dispatch=False)
        self.assertTrue(s.guard_decision(st))

    def test_guard_two_schedules_same_slot(self):
        # 1 日以上遅れた前日便が当日の枠で走った後、当日の schedule が来ても二重にしない
        runs = [{"databaseId": 11, "event": "schedule", "createdAt": "2026-12-03T05:00:00Z"},
                {"databaseId": 10, "event": "schedule", "createdAt": "2026-12-03T03:40:00Z"}]
        st = self._st(runs, {10: view("schedule")}, u("2026-12-03T03:30:00"), exclude_id=11, count_failed_dispatch=False)
        self.assertTrue(s.guard_decision(st))

    def test_guard_runs_when_nothing(self):
        runs = [{"databaseId": 11, "event": "schedule", "createdAt": "2026-12-03T05:00:00Z"}]
        st = self._st(runs, {}, u("2026-12-03T03:30:00"), exclude_id=11, count_failed_dispatch=False)
        self.assertFalse(s.guard_decision(st))

    def test_guard_failed_dispatch_lets_schedule_run(self):
        runs = [{"databaseId": 3, "event": "workflow_dispatch", "createdAt": "2026-12-01T03:37:00Z"}]
        v = {3: view("workflow_dispatch", main="failure", conclusion="failure")}
        self.assertFalse(s.guard_decision(self._st(runs, v, u("2026-12-01T03:30:00"), count_failed_dispatch=False)))

    def test_read_error_is_error(self):
        runs = [{"databaseId": 3, "event": "schedule", "createdAt": "2026-12-01T03:37:00Z"}]
        st = self._st(runs, {}, u("2026-12-01T03:30:00"))
        self.assertEqual(st, s.ERROR)
        self.assertTrue(s.guard_decision(st))

    def test_pending_schedule_waits(self):
        runs = [{"databaseId": 4, "event": "schedule", "createdAt": "2026-12-01T03:31:00Z"}]
        v = {4: {"event": "schedule", "status": "queued", "conclusion": "", "jobs": []}}
        self.assertEqual(self._st(runs, v, u("2026-12-01T03:30:00")), s.PENDING)


class KickMain(unittest.TestCase):
    def _run(self, status):
        calls = []

        def fake_gh(args):
            calls.append(args)
            return mock.Mock(returncode=0, stdout="", stderr="")

        cfg = {"repo": "r", "grace_min": 90, "jobs": [{"workflow": "noon.yml", "time": "12:30"}]}
        now = datetime(2026, 12, 2, 12, 35, tzinfo=k.JST)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(k.yaml, "safe_load", return_value=cfg), \
                mock.patch.object(k, "CONFIG", mock.Mock(read_text=lambda **_: "")), \
                mock.patch.object(k, "STATE", Path(tmp.name) / "state.json"), \
                mock.patch.object(k, "datetime", mock.Mock(now=lambda tz: now)), \
                mock.patch.object(s, "check_slot", return_value=status) as cs, \
                mock.patch.object(s, "_gh", side_effect=fake_gh), \
                mock.patch.object(sys, "argv", ["x"]):
            rc = k.main()
        return rc, calls, cs

    def test_slot_is_today_target(self):
        _, _, cs = self._run(s.NONE)
        self.assertEqual(cs.call_args.args[2], datetime(2026, 12, 2, 12, 30, tzinfo=k.JST))

    def test_kicks_when_none(self):
        _, calls, _ = self._run(s.NONE)
        self.assertEqual(calls[0][:3], ["workflow", "run", "noon.yml"])

    def test_no_kick_when_served_pending_or_error(self):
        for st in (s.SERVED, s.PENDING, s.ERROR):
            rc, calls, _ = self._run(st)
            self.assertEqual(calls, [], st)
        self.assertEqual(self._run(s.ERROR)[0], 1)


class DayJobs(unittest.TestCase):
    """日中便（day_jobs）: 枠ごとに 1 回・daytime=true つきで起動・本便専用ステップでは数えない。"""

    CFG = {
        "repo": "r", "grace_min": 90,
        "jobs": [{"workflow": "t.yml", "time": "05:00", "main_marker_step": M}],
        "day_jobs": [{"workflow": "t.yml", "times": ["09:00", "11:00"], "inputs": {"daytime": "true"}}],
    }

    def test_expand_ids(self):
        self.assertEqual([j["id"] for j in k.expand_jobs(self.CFG)], ["t.yml", "t.yml@09:00", "t.yml@11:00"])

    def test_due_only_this_slot_and_once(self):
        now = datetime(2026, 12, 12, 11, 20, tzinfo=k.JST)
        self.assertEqual(k.due_jobs(self.CFG, now, {}), ["t.yml@11:00"])
        self.assertEqual(k.due_jobs(self.CFG, now, {"t.yml@11:00": "2026-12-12"}), [])

    def test_slot_time(self):
        now = datetime(2026, 12, 12, 11, 20, tzinfo=k.JST)
        self.assertEqual(k.slot_time(self.CFG, "t.yml@11:00", now), datetime(2026, 12, 12, 11, 0, tzinfo=k.JST))

    def test_kick_passes_inputs_and_no_marker(self):
        calls = []
        now = datetime(2026, 12, 12, 11, 5, tzinfo=k.JST)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(k.yaml, "safe_load", return_value=self.CFG), \
                mock.patch.object(k, "CONFIG", mock.Mock(read_text=lambda **_: "")), \
                mock.patch.object(k, "STATE", Path(tmp.name) / "state.json"), \
                mock.patch.object(k, "datetime", mock.Mock(now=lambda tz: now)), \
                mock.patch.object(s, "check_slot", return_value=s.NONE) as cs, \
                mock.patch.object(s, "_gh", side_effect=lambda a: calls.append(a) or mock.Mock(returncode=0, stdout="", stderr="")), \
                mock.patch.object(sys, "argv", ["x"]):
            k.main()
        self.assertIsNone(cs.call_args.args[3])
        self.assertIn(["workflow", "run", "t.yml", "-R", "r", "--ref", "main", "-f", "daytime=true"], calls)

    def test_disabled_daytime_not_kicked(self):
        calls = []
        now = datetime(2026, 12, 12, 11, 5, tzinfo=k.JST)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def fake(a):
            calls.append(a)
            return mock.Mock(returncode=0, stdout="1\n" if a[0] == "variable" else "", stderr="")

        with mock.patch.object(k.yaml, "safe_load", return_value=self.CFG), \
                mock.patch.object(k, "CONFIG", mock.Mock(read_text=lambda **_: "")), \
                mock.patch.object(k, "STATE", Path(tmp.name) / "state.json"), \
                mock.patch.object(k, "datetime", mock.Mock(now=lambda tz: now)), \
                mock.patch.object(s, "check_slot", return_value=s.NONE) as cs, \
                mock.patch.object(s, "_gh", side_effect=fake), \
                mock.patch.object(sys, "argv", ["x"]):
            k.main()
        self.assertEqual([c[0] for c in calls], ["variable"])
        cs.assert_not_called()

    def test_guard_marker_only_for_main_cron(self):
        self.assertEqual(s.marker_for(self.CFG, "t.yml", "0 20 * * *"), M)
        self.assertIsNone(s.marker_for(self.CFG, "t.yml", "0 0-12/2 * * *"))


class ConfigMatchesWorkflows(unittest.TestCase):
    def test_day_jobs_match_cron(self):
        cfg = s.load_config()
        for j in cfg.get("day_jobs") or []:
            text = (REPO / ".github" / "workflows" / j["workflow"]).read_text(encoding="utf-8")
            crons = [c for c in re.findall(r'cron:\s*"([^"]+)"', text) if "-" in c.split()[1]]
            self.assertTrue(crons, j["workflow"])
            hours = s._field(crons[0].split()[1], 0, 23)
            self.assertEqual(sorted((int(t.split(":")[0]) - 9) % 24 for t in j["times"]), sorted(hours))
            self.assertEqual({t.split(":")[1] for t in j["times"]}, {crons[0].split()[0].zfill(2)})

    """config の time と workflow の schedule cron が同じ枠を指すこと・guard が入っていること。"""

    def test_time_and_cron_and_guard(self):
        cfg = s.load_config()
        for j in cfg["jobs"]:
            text = (REPO / ".github" / "workflows" / j["workflow"]).read_text(encoding="utf-8")
            self.assertIn("uses: ./.github/workflows/_kick-guard.yml", text, j["workflow"])
            crons = re.findall(r'cron:\s*"([^"]+)"', text)
            hh, mm = (int(x) for x in j["time"].split(":"))
            uh = (hh - 9) % 24
            hit = [c for c in crons if c.split()[0] == str(mm) and c.split()[1] == str(uh)]
            self.assertTrue(hit, f"{j['workflow']}: {j['time']} JST に当たる cron が無い {crons}")
            if j.get("weekdays"):
                self.assertEqual(sorted(j["weekdays"]), sorted(s._field(hit[0].split()[4], 0, 7)), j["workflow"])

    def test_guard_settings_from_config(self):
        g = s.guard_settings(s.load_config())
        self.assertEqual(set(g), set(s.DEFAULTS))

    def test_only_triage_has_marker(self):
        self.assertEqual(list(k.marker_steps(s.load_config())), ["jarvis-dashboard-gmail-triage.yml"])
        self.assertEqual(s.marker_for(s.load_config(), "jarvis-dashboard-gmail-triage.yml"), M)


if __name__ == "__main__":
    unittest.main()

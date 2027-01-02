"""物件問合せの「ふるい線」（114→511・2026-12-05 松野さん決定）。

架空データだけを使う（物件名・取引先名・実際の金額は書かない）。DB は偽物、送信はしない。
"""
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_inquiry_sieve as sieve  # noqa: E402
import jarvis_kurashift_re_inquiry_rules as rules  # noqa: E402
import jarvis_property_gate_lib as lib  # noqa: E402

CFG = {
    "inquiry_sieve": {
        "prefectures": ["愛知", "岐阜", "三重"],
        "area_aliases": ["見本台"],
        "min_surface_yield_pct": 13.0,
        "detached_max_price_man": 500,
        "land_ratio_min_pct": 100,
        "flood_depth_max_m": 3.0,
        "urbanization_control_keywords": ["市街化調整"],
        "no_rebuild_keywords": ["再建築不可"],
        "building_always_b": True,
        "trial": {
            "id": "trial-test",
            "start": "2026-12-10",
            "end": "",
            "days": 14,
            "auto_daily_cap": 3,
            "auto_weekly_cap": 10,
        },
    }
}
ACTIVE = {"active": True, "trial_id": "trial-test", "reason": "",
          "auto_daily_cap": 3, "auto_weekly_cap": 10}
TO_EV = {"tier3": False, "has_to": True, "badges": []}


def deal(**over):
    """全条件に合う架空の戸建。over で項目を差し替える（grok_* は grok 側）。"""
    g = {
        "listen_value": "聞く",
        "location": "愛知県見本市",
        "hazard_flood": "0.5〜3.0m帯",
        "land_appraisal_man": "500",
    }
    d = {
        "id": "d-1",
        "title": "見本 戸建",
        "source": "mail",
        "status": "info",
        "inquiry_status": "none",
        "match_score": 3.0,
        "structure": "戸建",
        "price_man": 400,
        "yield_pct": 14,
    }
    for k, v in over.items():
        if k.startswith("grok_"):
            key = k[5:]
            if v is None:
                g.pop(key, None)
            else:
                g[key] = v
        elif v is None:
            d.pop(k, None)
        else:
            d[k] = v
    d["summary_json"] = {"grok": g}
    return d


def lane_of(d, trial=ACTIVE, ev=TO_EV):
    with mock.patch.object(sieve, "sieve_config", side_effect=lambda cfg=None: _sc()), \
            mock.patch.object(sieve, "trial_status", return_value=trial), \
            mock.patch.object(rules, "evaluate_inquiry_candidate", return_value=ev):
        return lib.classify_lane(d)


_REAL_SC = sieve.sieve_config


def _sc():
    return _REAL_SC(CFG)


class BoundaryTest(unittest.TestCase):
    def test_all_pass_is_a_with_auto(self):
        r = lane_of(deal())
        self.assertEqual(r["lane"], "A")
        self.assertTrue(r["auto_send"])
        self.assertEqual(r["reason_code"], "sieve_pass")

    def test_yield_boundary(self):
        self.assertEqual(lane_of(deal(yield_pct=13))["lane"], "A")
        self.assertEqual(lane_of(deal(yield_pct=12.99))["lane"], "B")

    def test_price_boundary(self):
        self.assertEqual(lane_of(deal(price_man=500, grok_land_appraisal_man="600"))["lane"], "A")
        self.assertEqual(lane_of(deal(price_man=501, grok_land_appraisal_man="600"))["lane"], "B")

    def test_land_ratio_boundary(self):
        self.assertEqual(lane_of(deal(grok_land_appraisal_man="400"))["lane"], "A")  # 100%
        r = lane_of(deal(grok_land_appraisal_man="396"))  # 99%
        self.assertEqual((r["lane"], r["reason_code"]), ("B", "sieve_fail_1"))

    def test_flood_boundary(self):
        self.assertEqual(sieve.flood_depth_floor_m("0.5〜3.0m"), 0.5)
        self.assertEqual(sieve.flood_depth_floor_m("3.0〜5.0m"), 3.0)
        self.assertEqual(sieve.flood_depth_floor_m("5m以上"), 5.0)
        self.assertEqual(sieve.flood_depth_floor_m("2.9〜3.0m"), 2.9)
        self.assertEqual(sieve.flood_depth_floor_m("0.5m未満"), 0.0)
        self.assertEqual(sieve.flood_depth_floor_m("該当なし"), 0.0)
        # 距離・標高は深さとして読まない
        self.assertEqual(sieve.flood_depth_floor_m("なし(約240m内に色なし・標高1.4m)"), 0.0)
        self.assertEqual(sieve.flood_depth_floor_m("なし(川沿いは西約80–100mから着色)"), 0.0)
        self.assertIsNone(sieve.flood_depth_floor_m("該当"))
        self.assertIsNone(sieve.flood_depth_floor_m("注意（要確認）"))
        self.assertEqual(lane_of(deal(grok_hazard_flood="2.9〜3.0m"))["lane"], "A")
        r = lane_of(deal(grok_hazard_flood="該当"))
        self.assertEqual((r["lane"], r["reason_code"]), ("B", "sieve_unknown"))
        self.assertEqual(lane_of(deal(grok_hazard_flood="3.0〜5.0m"))["lane"], "B")

    def test_location(self):
        self.assertEqual(lane_of(deal(grok_location="岐阜県見本町"))["lane"], "A")
        self.assertEqual(lane_of(deal(grok_location="三重県見本町"))["lane"], "A")
        self.assertEqual(lane_of(deal(grok_location=None, area="見本台"))["lane"], "A")
        r = lane_of(deal(grok_location="静岡県見本町"))
        self.assertEqual((r["lane"], r["sieve"]["fails"]), ("B", ["location"]))

    def test_keywords(self):
        r = lane_of(deal(title="見本 戸建 市街化調整区域"))
        self.assertEqual((r["lane"], r["sieve"]["fails"]), ("B", ["urbanization_control"]))
        r = lane_of(deal(title="見本 戸建 再建築不可"))
        self.assertEqual((r["lane"], r["sieve"]["fails"]), ("B", ["no_rebuild"]))


class LaneRuleTest(unittest.TestCase):
    def test_one_miss_is_b(self):
        r = lane_of(deal(yield_pct=10))
        self.assertEqual(r["lane"], "B")
        self.assertIn("表面利回り", r["reason"])
        self.assertFalse(r.get("auto_send"))

    def test_two_misses_is_c(self):
        r = lane_of(deal(yield_pct=10, price_man=800, grok_land_appraisal_man="900"))
        self.assertEqual((r["lane"], r["reason_code"]), ("C", "sieve_fail_2plus"))

    def test_building_is_always_b(self):
        r = lane_of(deal(structure="アパート", title="見本 一棟アパート"))
        self.assertEqual((r["lane"], r["reason_code"]), ("B", "sieve_building"))
        # 他が全部外れても 1棟は毎回提案
        r = lane_of(deal(structure="アパート", title="見本 一棟アパート", yield_pct=5,
                         grok_location="静岡県見本町"))
        self.assertEqual(r["lane"], "B")

    def test_unit_is_not_detached(self):
        r = lane_of(deal(structure="区分マンション", title="見本 区分"))
        self.assertEqual(r["sieve"]["fails"], ["detached_price"])

    def test_land_unknown_is_b(self):
        r = lane_of(deal(grok_land_appraisal_man=None))
        self.assertEqual((r["lane"], r["reason_code"]), ("B", "sieve_unknown"))
        self.assertIn("土地値", r["reason"])
        self.assertFalse(r.get("auto_send"))

    def test_orca_is_b(self):
        r = lane_of(deal(source="orca"))
        self.assertEqual(r["lane"], "B")
        self.assertFalse(r.get("auto_send"))

    def test_no_to_is_b(self):
        r = lane_of(deal(), ev={"tier3": False, "has_to": False})
        self.assertEqual((r["lane"], r["reason_code"]), ("B", "sieve_pass_no_to"))

    def test_outside_trial_is_b(self):
        off = {"active": False, "trial_id": "trial-test", "reason": "trial_ended"}
        r = lane_of(deal(), trial=off)
        self.assertEqual((r["lane"], r["reason_code"]), ("B", "sieve_pass_trial_off"))
        self.assertFalse(r.get("auto_send"))

    def test_grok_skip_stays_c(self):
        self.assertEqual(lane_of(deal(grok_listen_value="見送り"))["lane"], "C")


class TrialWindowTest(unittest.TestCase):
    def test_empty_start_is_inactive(self):
        cfg = {"inquiry_sieve": {**CFG["inquiry_sieve"], "trial": {"id": "t", "start": ""}}}
        self.assertFalse(sieve.trial_status(cfg, today=date(2026, 12, 10))["active"])

    def test_window_two_weeks(self):
        f = lambda d: sieve.trial_status(CFG, today=d)  # noqa: E731
        self.assertFalse(f(date(2026, 12, 9))["active"])
        self.assertTrue(f(date(2026, 12, 10))["active"])
        self.assertTrue(f(date(2026, 12, 23))["active"])  # 14日目
        r = f(date(2026, 12, 24))
        self.assertEqual((r["active"], r["reason"]), (False, "trial_ended"))
        self.assertEqual(r["end"], "2026-12-23")
        self.assertEqual(r["auto_daily_cap"], 3)

    def test_explicit_end(self):
        cfg = {"inquiry_sieve": {**CFG["inquiry_sieve"],
                                 "trial": {**CFG["inquiry_sieve"]["trial"], "end": "2026-12-12"}}}
        self.assertFalse(sieve.trial_status(cfg, today=date(2026, 12, 13))["active"])

    def test_bad_date_is_inactive(self):
        cfg = {"inquiry_sieve": {**CFG["inquiry_sieve"],
                                 "trial": {**CFG["inquiry_sieve"]["trial"], "start": "12/10"}}}
        r = sieve.trial_status(cfg, today=date(2026, 12, 10))
        self.assertFalse(r["active"])
        self.assertTrue(r["reason"].startswith("trial_unreadable"))

    def test_missing_section_is_inactive(self):
        self.assertFalse(sieve.trial_status({}, today=date(2026, 12, 10))["active"])

    def test_repo_config_trial_2(self):
        """12/21 松野さん決定: 2週間延長。印は sieve-trial-2、開始日はマージ時に入れる（空の間は無効）。"""
        cfg = rules.load_config()
        t = cfg["inquiry_sieve"]["trial"]
        self.assertEqual(t["id"], "sieve-trial-2")
        self.assertEqual((int(t["days"]), int(t["auto_daily_cap"]), int(t["auto_weekly_cap"])), (14, 3, 10))
        self.assertEqual(str(t.get("end") or ""), "")
        start = str(t.get("start") or "")
        if not start:
            r = sieve.trial_status(cfg, today=date(2026, 12, 25))
            self.assertEqual((r["active"], r["reason"]), (False, "trial_not_started"))
            return
        from datetime import timedelta

        d0 = date.fromisoformat(start)
        self.assertGreaterEqual(d0, date(2026, 12, 22))
        f = lambda d: sieve.trial_status(cfg, today=d)  # noqa: E731
        self.assertFalse(f(d0 - timedelta(days=1))["active"])
        self.assertTrue(f(d0)["active"])
        self.assertTrue(f(d0 + timedelta(days=13))["active"])
        self.assertEqual(f(d0 + timedelta(days=14))["reason"], "trial_ended")


# --- 511 キュー（上限・期間・全停止） ----------------------------------------

class Q:
    def __init__(self, sb, table):
        self.sb, self.table, self.op, self.f = sb, table, "select", []

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.f.append(("eq", k, v))
        return self

    def in_(self, k, v):
        self.f.append(("in", k, v))
        return self

    def gte(self, k, v):
        self.f.append(("gte", k, v))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def insert(self, row):
        self.op = "insert"
        self.sb.inserts.append(row)
        return self

    def update(self, row):
        self.op = "update"
        self.sb.updates.append(row)
        return self

    def execute(self):
        class R:
            data: list = []

        r = R()
        if self.op == "insert":
            r.data = [{"id": "job-new"}]
        elif self.op == "update":
            r.data = []
        elif self.table == "kurashift_jobs":
            since = [v for (op, k, v) in self.f if k == "created_at"]
            if not since:
                r.data = []  # 二重ジョブ確認
            else:
                today = since[0] >= lib._today_start_utc_iso()
                r.data = self.sb.jobs_today if today else self.sb.jobs_week
        else:
            r.data = []
        return r


class SB:
    def __init__(self, today_auto=0, today_human=0, week_auto=0):
        auto = {"payload": {"auto": True}, "status": "succeeded"}
        human = {"payload": {}, "status": "succeeded"}
        self.jobs_today = [auto] * today_auto + [human] * today_human
        self.jobs_week = [auto] * max(week_auto, today_auto) + [human] * today_human
        self.inserts, self.updates = [], []

    def table(self, name):
        return Q(self, name)


class Enqueue511Test(unittest.TestCase):
    def setUp(self):
        self.p = [
            mock.patch.dict(os.environ, {rules.SEND_STOP_ENV: ""}),
            mock.patch.object(rules, "inquiry_send_stop_reason", return_value=""),
            mock.patch.object(sieve, "trial_status", return_value=ACTIVE),
            mock.patch.object(lib, "daily_send_cap", return_value=5),
        ]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()

    def enq(self, sb, auto=True, dry_run=False):
        return lib.enqueue_inquiry_job(sb, deal(), source="t", auto=auto, dry_run=dry_run)

    def test_auto_marks_trial(self):
        sb = SB()
        r = self.enq(sb)
        self.assertEqual(r.get("job_id"), "job-new")
        payload = sb.inserts[0]["payload"]
        self.assertEqual(payload["trial_id"], "trial-test")
        self.assertEqual(payload["reason_code"], "sieve_pass")
        self.assertTrue(payload["auto"])
        gate = sb.updates[0]["summary_json"]["property_gate"]
        self.assertEqual(gate["trial_id"], "trial-test")

    def test_overlapping_sources_skip_only_the_active_deal_conflict(self):
        from postgrest.exceptions import APIError
        from jarvis_property_gate_114 import hand_a_to_511

        lane = {"lane": "A", "auto_send": True}
        conflict = APIError({"code": "23505", "message":
            'duplicate key value violates unique constraint "kurashift_jobs_active_inquiry_deal_uidx"'})
        with mock.patch.object(Q, "insert", side_effect=conflict), mock.patch("jarvis_property_gate_114.post_slack") as report:
            for source in ("gate_114_auto_a", "tier3_via_114_a"):
                result = hand_a_to_511(SB(), deal(), lane, source=source, dry_run=False)
                self.assertEqual(result, {"ok": True, "skipped": "job_exists"})
            report.assert_not_called()
        with mock.patch.object(Q, "insert", side_effect=APIError({"code": "23505", "message": "another index"})):
            with self.assertRaises(APIError):
                self.enq(SB())

    def test_daily_auto_cap_3(self):
        self.assertTrue(self.enq(SB(today_auto=2), dry_run=True).get("dry_run"))
        r = self.enq(SB(today_auto=3))
        self.assertEqual(r.get("skipped"), "auto_daily_cap")

    def test_weekly_auto_cap_10(self):
        self.assertTrue(self.enq(SB(week_auto=9), dry_run=True).get("dry_run"))
        sb = SB(week_auto=10)
        self.assertEqual(self.enq(sb).get("skipped"), "auto_weekly_cap")
        self.assertEqual(sb.inserts, [])

    def test_human_jobs_do_not_use_auto_cap_but_overall_cap_applies(self):
        # 人の分が2件あっても自動分は0件なので積める
        self.assertTrue(self.enq(SB(today_human=2), dry_run=True).get("dry_run"))
        # 全経路の1日上限（daily_send_cap=5）には人の分も入る
        self.assertEqual(self.enq(SB(today_human=5)).get("skipped"), "daily_cap")

    def test_human_yes_is_not_stopped_by_caps_or_trial(self):
        off = {"active": False, "trial_id": "trial-test", "reason": "trial_ended"}
        with mock.patch.object(sieve, "trial_status", return_value=off):
            r = self.enq(SB(today_auto=3, week_auto=10, today_human=5), auto=False, dry_run=True)
        self.assertTrue(r.get("dry_run"))

    def test_outside_trial_no_auto(self):
        off = {"active": False, "trial_id": "trial-test", "reason": "trial_not_started"}
        sb = SB()
        with mock.patch.object(sieve, "trial_status", return_value=off):
            r = self.enq(sb)
        self.assertEqual(r.get("skipped"), "trial_inactive")
        self.assertEqual(sb.inserts, [])

    def test_send_stop_stops(self):
        sb = SB()
        with mock.patch.object(rules, "inquiry_send_stop_reason", return_value="config:inquiry_send_stop"):
            for auto in (True, False):
                self.assertEqual(self.enq(sb, auto=auto).get("skipped"), "send_stopped")
        self.assertEqual((sb.inserts, sb.updates), ([], []))

    def test_auto_refuses_orca(self):
        sb = SB()
        r = lib.enqueue_inquiry_job(sb, deal(source="orca"), source="t", auto=True)
        self.assertEqual(r.get("skipped"), "orca_requires_b")


class ReportLineTest(unittest.TestCase):
    def test_report_posted_only_when_queued(self):
        import jarvis_property_gate_114 as g

        lane = {"lane": "A", "auto_send": True}
        posts = []
        with mock.patch.object(g, "post_slack", side_effect=lambda ch, t, **k: posts.append((ch, t)) or {"ok": True}), \
                mock.patch.object(sieve, "trial_status", return_value=ACTIVE), \
                mock.patch.object(lib, "enqueue_inquiry_job", return_value={"ok": True, "job_id": "j1"}):
            with mock.patch.dict("os.environ", {"JARVIS_REPORT_QUIET_100": "0"}):  # 旧の出し方（戻し）
                g.hand_a_to_511(None, deal(), lane, source="t", dry_run=False)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][0], "report")
        self.assertEqual(len(posts[0][1].splitlines()), 1)
        self.assertIn("trial-test", posts[0][1])
        posts.clear()
        # 新ルール（2026-12-11〜）: 積めた済みの報告も #report に出さず、結果は戻り値（実行ログ）に残す
        with mock.patch.object(g, "post_slack", side_effect=lambda ch, t, **k: posts.append((ch, t)) or {"ok": True}), \
                mock.patch.object(sieve, "trial_status", return_value=ACTIVE), \
                mock.patch.object(lib, "enqueue_inquiry_job", return_value={"ok": True, "job_id": "j2"}):
            r = g.hand_a_to_511(None, deal(), lane, source="t", dry_run=False)
        self.assertEqual(posts, [])
        self.assertEqual(r["job_id"], "j2")
        self.assertEqual(r["report"]["skipped"], "quiet_normal_logged_only")
        with mock.patch.object(g, "post_slack", side_effect=lambda ch, t, **k: posts.append((ch, t)) or {"ok": True}), \
                mock.patch.object(lib, "enqueue_inquiry_job", return_value={"ok": True, "skipped": "auto_daily_cap"}):
            g.hand_a_to_511(None, deal(), lane, source="t", dry_run=False)
        self.assertEqual(posts, [])

    def test_held_a_is_not_marked_done(self):
        import jarvis_property_gate_114 as g

        st = {"deals": {}, "by_fp": {}}
        with mock.patch.object(g, "heal_handoff_status", return_value=None), \
                mock.patch.object(g, "classify_lane", return_value={"lane": "A", "auto_send": True, "reason": "x"}), \
                mock.patch.object(lib, "enqueue_inquiry_job", return_value={"ok": True, "skipped": "auto_weekly_cap"}):
            out = g.process_deal(None, deal(), st=st, post=True, dry_run=False, force=False, run_a511=False)
        self.assertEqual(out["held"], "auto_weekly_cap")
        self.assertEqual(st["deals"], {})


if __name__ == "__main__":
    unittest.main()

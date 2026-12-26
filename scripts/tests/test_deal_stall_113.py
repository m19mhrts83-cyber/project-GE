#!/usr/bin/env python3
"""113 停滞案件の見回り（試運転・dry-run）の単体テスト。架空データ・一時フォルダのみ。ネットワーク不要。"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_deal_stall_113 as m  # noqa: E402

TODAY = dt.date(2026, 12, 21)


def deal(did="x1", status="offer", updated="2026-12-20T09:00:00+09:00", **sj):
    return {"id": did, "status": status, "updated_at": updated, "summary_json": sj, "_events": [], "_comms": []}


class AnalyzeTest(unittest.TestCase):
    def test_fresh_deal_not_stalled(self):
        r = m.analyze([deal()], TODAY)
        self.assertEqual((r["targets"], r["stalled"]), (1, 0))

    def test_14_days_is_stalled_mid(self):
        """2026-12-21 松野さん Q1=B: 14日動きなし＝中。"""
        r = m.analyze([deal(updated="2026-12-07T09:00:00+09:00")], TODAY)
        self.assertEqual(r["stalled"], 1)
        self.assertEqual(r["by_priority"], {"high": 0, "mid": 1, "low": 0})

    def test_priority_bands(self):
        """Q1=B: 14日＝中・21日＝高・内見日超過＝中・次回確認日の超過だけ＝低。"""
        self.assertEqual((m.MID_DAYS, m.HIGH_DAYS), (14, 21))
        self.assertEqual(m.priority_for(30, False, False), "high")
        self.assertEqual(m.priority_for(21, False, False), "high")
        self.assertEqual(m.priority_for(20, False, False), "mid")
        self.assertEqual(m.priority_for(14, False, False), "mid")
        self.assertEqual(m.priority_for(13, True, False), "low")
        self.assertEqual(m.priority_for(3, False, True), "mid")
        self.assertEqual(m.priority_for(None, True, False), "low")
        self.assertEqual(m.priority_for(25, False, True), "high")

    def test_event_or_comm_resets_idle(self):
        d = deal(updated="2026-10-01T09:00:00+09:00")
        d["_comms"] = ["2026-12-19T09:00:00+09:00"]
        self.assertEqual(m.analyze([d], TODAY)["stalled"], 0)

    def test_due_check_date_counts(self):
        d = deal(status="info", updated="2026-12-20T09:00:00+09:00", pursue=True,
                 slack_deal_active={"ts": "1.1", "state": "active", "next_check_at": "2026-12-20"})
        r = m.analyze([d], TODAY)
        self.assertEqual((r["stalled"], r["due"]), (1, 1))

    def test_viewing_date_passed(self):
        d = deal(status="viewing", viewing={"step": "scheduled", "date": "2026-12-10"})
        r = m.analyze([d], TODAY)
        self.assertEqual((r["stalled"], r["viewing_overdue"]), (1, 1))
        d2 = deal(status="viewing", viewing={"step": "done", "date": "2026-12-10"})
        self.assertEqual(m.analyze([d2], TODAY)["viewing_overdue"], 0)

    def test_auto_candidate_and_passed_excluded(self):
        ds = [deal("a", "viewing", viewing={"step": "candidate"}), deal("b", "passed"), deal("c", "purchased")]
        r = m.analyze(ds, TODAY)
        self.assertEqual((r["targets"], r["not_target"]), (0, 3))

    def test_no_date_is_counted_not_hidden(self):
        d = deal(updated=None)
        r = m.analyze([d], TODAY)
        self.assertEqual((r["targets"], r["no_date"], r["stalled"]), (1, 1, 0))

    def test_items_have_no_names_or_amounts(self):
        """案件 id は持つ（画面で名前を引くため）が、名前・地名・金額は持たない。"""
        d = deal("fake-id-123", updated="2026-10-01T09:00:00+09:00")
        d["title"] = "架空タイトル"
        d["area"] = "架空の町"
        d["price_man"] = 999
        r = m.analyze([d], TODAY)
        dumped = json.dumps(r, ensure_ascii=False)
        for bad in ("架空タイトル", "架空の町", "999"):
            self.assertNotIn(bad, dumped)
        self.assertEqual(r["items"][0]["deal_id"], "fake-id-123")


class TrialTest(unittest.TestCase):
    def test_sample_run_and_log(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td)
            res = m.run_trial(sample=True, state_dir=st, today=TODAY, env={})
            m.save_run(res, st)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["summary"]["targets"], 4)
            self.assertEqual(res["summary"]["stalled"], 3)
            self.assertTrue((st / "daily_log.jsonl").is_file())
            self.assertFalse((st / "latest.json").exists(), "見本は latest.json を上書きしない")
            for n in ("n06", "n07"):
                self.assertEqual(next(s for s in res["steps"] if s["step"] == n)["state"], "not_run")

    def test_real_run_writes_latest(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td)
            res = m.run_trial(sample=False, state_dir=st, today=TODAY, env={}, deals_override=[deal()])
            m.save_run(res, st)
            self.assertTrue((st / "latest.json").is_file())

    def test_disabled_switch(self):
        res = m.run_trial(sample=True, state_dir=Path("/nonexistent"), today=TODAY,
                          env={"JARVIS_DEAL_STALL_113_DISABLE": "1"})
        self.assertEqual(res["status"], "skipped_disabled")

    def test_read_failure_is_failed_not_zero(self):
        with mock.patch.object(m, "fetch_live", return_value=([], "接続情報なし:x", 0)):
            res = m.run_trial(sample=False, state_dir=Path("/nonexistent"), today=TODAY, env={})
        self.assertEqual(res["status"], "failed")
        self.assertIsNone(res["summary"]["stalled"])
        self.assertIn("停滞 0 件ではない", m.format_summary(res))

    def test_no_write_functions_touched(self):
        """試運転は書き込み系（save_state・Slack）を呼ばない。"""
        with mock.patch.object(m.base, "save_state") as ss, mock.patch.object(m.base, "Slack") as sl:
            m.run_trial(sample=True, state_dir=Path("/nonexistent"), today=TODAY, env={})
        ss.assert_not_called()
        sl.assert_not_called()

    def test_no_apply_flag(self):
        with self.assertRaises(SystemExit):
            m.main(["trial", "--apply"])

    def test_summary_format(self):
        res = m.run_trial(sample=True, state_dir=Path("/nonexistent"), today=TODAY, env={})
        text = m.format_summary(res)
        self.assertTrue(text.startswith("【113 物件買進め確認係"))
        self.assertIn("停滞 3件", text)


class FakeTable:
    def __init__(self, sink, fail=False):
        self.sink, self.fail = sink, fail

    def upsert(self, row, on_conflict=None):
        if self.fail:
            raise RuntimeError("relation does not exist")
        self.sink.append((row, on_conflict))
        return self

    def execute(self):
        return mock.Mock(data=[{}])


class FakeSb:
    def __init__(self, fail=False):
        self.rows, self.fail, self.tables = [], fail, []

    def table(self, name):
        self.tables.append(name)
        return FakeTable(self.rows, self.fail)


class RecordTest(unittest.TestCase):
    """n07: 見回り1回ごとに Supabase deal_stall_113_runs へ1行（2026-12-21 松野さん Q2）。"""

    def stalled_deals(self):
        a = deal("fake-a", updated="2026-11-20T09:00:00+09:00")
        a["title"], a["price_man"] = "架空タイトル", 4321
        return [a, deal("fake-b", updated="2026-12-05T09:00:00+09:00"), deal("fake-c")]

    def test_record_writes_one_row_without_names(self):
        sb = FakeSb()
        res = m.run_trial(sample=False, state_dir=Path("/nonexistent"), today=TODAY, env={}, record=True,
                          deals_override=self.stalled_deals(), sb=sb, trigger="monday_card")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(sb.tables, ["deal_stall_113_runs"])
        row, conflict = sb.rows[0]
        self.assertEqual(conflict, "run_id")
        self.assertEqual((row["trigger"], row["status"], row["stalled"], row["high"], row["mid"]),
                         ("monday_card", "ok", 2, 1, 1))
        self.assertEqual(row["day"], "2026-12-21")
        self.assertEqual({i["deal_id"] for i in row["items"]}, {"fake-a", "fake-b"})
        dumped = json.dumps(row, ensure_ascii=False)
        for bad in ("架空タイトル", "4321"):
            self.assertNotIn(bad, dumped)
        self.assertEqual(next(s for s in res["steps"] if s["step"] == "n07")["state"], "executed")

    def test_sample_never_records(self):
        sb = FakeSb()
        res = m.run_trial(sample=True, state_dir=Path("/nonexistent"), today=TODAY, env={}, record=True, sb=sb)
        self.assertEqual(sb.rows, [])
        self.assertEqual(res["mode"], "dry-run")

    def test_write_failure_is_failed(self):
        res = m.run_trial(sample=False, state_dir=Path("/nonexistent"), today=TODAY, env={}, record=True,
                          deals_override=self.stalled_deals(), sb=FakeSb(fail=True))
        self.assertEqual(res["status"], "failed")
        self.assertTrue(any("記録が書けない" in f for f in res["summary"]["failures"]))

    def test_read_failure_still_records_failed_row(self):
        sb = FakeSb()
        with mock.patch.object(m, "fetch_live", return_value=([], "案件の読み取り失敗:X", 0)):
            res = m.run_trial(sample=False, state_dir=Path("/nonexistent"), today=TODAY, env={}, record=True, sb=sb)
        self.assertEqual(res["status"], "failed")
        row = sb.rows[0][0]
        self.assertEqual((row["status"], row["stalled"]), ("failed", None))


class MondayHeadTest(unittest.TestCase):
    """n08: 月曜カードの頭の1行（2026-12-21 松野さん Q3=A）。"""

    def test_head_line_counts_and_link(self):
        sb = FakeSb()
        a = deal("fake-a", updated="2026-11-20T09:00:00+09:00")
        with mock.patch.object(m, "fetch_live", return_value=([a], None, 1)):
            line, failed = m.monday_head(sb, TODAY, apply=True, env={})
        self.assertFalse(failed)
        self.assertTrue(line.startswith("見回り: 停滞 1件（高 1／中 0／低 0）"))
        self.assertIn(m.DASHBOARD_URL, line)
        self.assertEqual(len(sb.rows), 1)

    def test_dry_run_does_not_record(self):
        sb = FakeSb()
        with mock.patch.object(m, "fetch_live", return_value=([deal()], None, 1)):
            line, failed = m.monday_head(sb, TODAY, apply=False, env={})
        self.assertFalse(failed)
        self.assertEqual(sb.rows, [])
        self.assertIn("停滞 0件", line)

    def test_failure_gives_no_line(self):
        with mock.patch.object(m, "fetch_live", return_value=([], "接続失敗:X", 0)):
            line, failed = m.monday_head(FakeSb(), TODAY, apply=True, env={})
        self.assertTrue(failed)
        self.assertIsNone(line)

    def test_disabled_is_quiet(self):
        line, failed = m.monday_head(FakeSb(), TODAY, apply=True, env={"JARVIS_DEAL_STALL_113_DISABLE": "1"})
        self.assertEqual((line, failed), (None, False))

    def test_card_carries_head_line(self):
        d = deal("fake-a", status="offer", slack_deal_active={"ts": "1.1", "state": "active",
                                                               "next_check_at": "2026-12-20", "last_moved_at": "2026-12-01"})
        card = m.base.build_ask_card([d], TODAY, "secret", "見回り: 停滞 1件")
        self.assertTrue(card["blocks"][0]["text"]["text"].startswith("見回り: 停滞 1件\n*どうしますか？*"))
        plain = m.base.build_ask_card([d], TODAY, "secret")
        self.assertTrue(plain["blocks"][0]["text"]["text"].startswith("*どうしますか？*"))


class FlowJsonTest(unittest.TestCase):
    """2026-12-21 松野さんの3問の答えが flow.json に入っている（番号・順序・接続は変えない）。"""

    def setUp(self):
        p = REPO / "docs/AIエージェントチーム/100_連絡・物件動向把握室/113_物件買進め確認係/flow.json"
        self.flow = json.loads(p.read_text(encoding="utf-8"))
        self.nodes = {n["id"]: n for n in self.flow["nodes"]}

    def test_decided_nodes_confirmed(self):
        for nid in ("n01", "n04", "n07", "n08"):
            self.assertEqual(self.nodes[nid]["confirmed"], "確定", nid)
            self.assertIn("決定済み", self.nodes[nid]["decision"], nid)

    def test_order_and_edges_unchanged(self):
        self.assertEqual([n["id"] for n in self.flow["nodes"]], [f"n0{i}" for i in range(1, 9)])
        self.assertEqual([(e["from"], e["to"]) for e in self.flow["edges"]],
                         [(f"n0{i}", f"n0{i + 1}") for i in range(1, 8)])

    def test_decisions_recorded_without_reason(self):
        self.assertEqual([d["id"] for d in self.flow["decided"]], ["D1", "D2", "D3"])
        self.assertIn("21日以上=高", self.flow["decided"][0]["decision"])
        self.assertIn("deal_stall_113_runs", self.nodes["n07"]["executor"])
        self.assertNotIn("U2", [u["id"] for u in self.flow["unconfirmed"]])

    def test_rules_match_flow(self):
        self.assertIn(f"{m.HIGH_DAYS}日以上=高", self.nodes["n04"]["process"])
        self.assertIn(f"{m.MID_DAYS}日以上か内見日超過=中", self.nodes["n04"]["process"])


if __name__ == "__main__":
    unittest.main()

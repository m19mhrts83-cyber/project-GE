"""報告ログの試作（scripts/jarvis_report_log.py）のテスト。Orca と Claude の記録は作り物で置き換える（中身は架空）。"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_report_log as rl  # noqa: E402

# 架空の時刻（UTC）: 着手 06:00:00、工兵の完了 06:04:00、提示 06:05:00
START_MS = int(datetime(2027, 1, 1, 6, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
WT = "wt-1::/tmp/ws/repo-9"

WORKER_SHOW = {
    "dispatch": {"dispatchedAt": "2027-01-01 06:00:00", "completedAt": "2027-01-01T06:04:00.000Z", "status": "completed"},
    "worker": {"state": "succeeded", "worktreeId": WT,
               "startOptions": {"agent": "claude", "runtime": {"model": "model-a", "effort": "high"}}},
}
ITEM_FIRST = {
    "item": {"links": [{"kind": "dispatch", "ref": "ctx_x1", "startedAt": START_MS, "settledAt": START_MS + 240_000}]},
    "events": [{"id": "e1", "kind": "status", "at": START_MS - 60_000, "data": {"to": "needs_you"}}],
    "nextCursor": "e1",
}
ITEM_NEXT = {
    "events": [
        {"id": "e2", "kind": "linked", "at": START_MS, "data": {}},
        {"id": "e3", "kind": "status", "at": START_MS + 300_000, "data": {"to": "needs_you"}},
        {"id": "e4", "kind": "status", "at": START_MS + 400_000, "data": {"to": "needs_you"}},
    ],
    "nextCursor": None,
}


def fake_run(args):
    if args[:2] == ["orchestration", "worker-show"]:
        return WORKER_SHOW if "ctx_x1" in args else None
    if args[:3] == ["bot", "item", "show"]:
        return ITEM_NEXT if "--after" in args else ITEM_FIRST
    if args[:2] == ["automations", "runs"]:
        return {"runs": [{"id": "run-7", "startedAt": START_MS, "status": "completed"}]}
    return None


ENTRY = {
    "id": "item-1/ctx_x1", "item": 1, "run": {"kind": "dispatch", "id": "ctx_x1"}, "agent_role": "工兵", "work_type": "資料の直し",
    "requested_at": "2027-01-01T14:55:00+09:00", "waits": [],
    "estimates": [
        {"said_at": "2027-01-01T15:00:00+09:00", "due": "2027-01-01T23:59:59+09:00", "formal_only": True},
        {"said_at": "2027-01-01T15:00:00+09:00", "due": "2027-01-01T15:10:00+09:00"},
        {"said_at": "2027-01-01T15:02:00+09:00", "minutes": 2},
    ],
    "claimed": {"started_at": "2027-01-01T15:00:00+09:00", "worker_done_at": "2027-01-01T15:04:01+09:00",
                "shown_at": "2027-01-01T15:05:30+09:00", "model": "model-a"},
}


class ActualTest(unittest.TestCase):
    def test_actual_from_orca(self):
        calls = []
        a = rl.actual_for(ENTRY, run=fake_run, models_of=lambda *x: calls.append(x) or {"model-a": 3})
        self.assertEqual(a["started_at"], "2027-01-01T15:00:00.000+09:00")
        self.assertEqual(a["worker_done_at"], "2027-01-01T15:04:00.000+09:00")
        # 着手より前の needs_you（e1）は数えず、着手の後の最初（e3）を提示とする
        self.assertEqual(a["shown_at"], "2027-01-01T15:05:00.000+09:00")
        self.assertEqual(a["shown_event"], "e3")
        self.assertEqual((a["model"], a["effort"], a["agent"]), ("model-a", "high", "claude"))
        self.assertEqual(a["worker_secs"], 240)
        self.assertEqual(a["start_to_shown_secs"], 300)
        self.assertEqual(a["request_to_shown_secs"], 600)
        self.assertIs(a["model_switched"], False)
        self.assertEqual(calls[0][3], Path(rl.CLAUDE_DIR) / "-tmp-ws-repo-9")

    def test_missing_is_not_zero(self):
        e = {**ENTRY, "run": {"kind": "dispatch", "id": "ctx_none"}, "item": None}
        a = rl.actual_for(e, run=fake_run, models_of=lambda *x: None)
        for k in ("started_at", "worker_done_at", "shown_at", "model", "models_seen", "model_switched"):
            self.assertEqual(a[k], rl.MISSING, k)
        self.assertIsNone(a["worker_secs"])

    def test_automation_run_has_no_end(self):
        e = {"id": "auto", "run": {"kind": "automation_run", "id": "run-7", "automation_id": "a1"}}
        a = rl.actual_for(e, run=fake_run, models_of=lambda *x: None)
        self.assertEqual(a["started_at"], "2027-01-01T15:00:00.000+09:00")
        self.assertEqual(a["worker_done_at"], rl.MISSING)
        self.assertEqual(a["state"], "completed")


class VarianceTest(unittest.TestCase):
    def setUp(self):
        self.a = rl.actual_for(ENTRY, run=fake_run, models_of=lambda *x: {"model-a": 1})

    def test_due_and_minutes(self):
        v = rl.variances(ENTRY, self.a)
        self.assertTrue(v[0]["formal_only"])
        # 期限 15:10 に対して 15:05 提示: -5分、見立ての窓 10分 → -50%
        self.assertEqual((v[1]["diff_secs"], v[1]["diff_pct"]), (-300, -50))
        # 2分の見立てに対して 処理 4分: +2分、+100%
        self.assertEqual((v[2]["kind"], v[2]["diff_secs"], v[2]["diff_pct"]), ("proc", 120, 100))

    def test_unknown_shown_is_not_replaced_by_worker_done(self):
        a = {**self.a, "shown_at": rl.MISSING}
        due = [v for v in rl.variances(ENTRY, a) if v["kind"] == "shown"]
        self.assertTrue(due)
        self.assertTrue(all(v["diff_secs"] is None and v["diff_pct"] is None for v in due))

    def test_minutes_range(self):
        e = {"estimates": [{"minutes": [3, 5]}, {"minutes": [6, 9]}]}
        v = rl.variances(e, self.a)
        self.assertEqual([(x["diff_secs"], x["diff_pct"]) for x in v], [(0, 0), (-120, -33)])

    def test_check(self):
        rows = {k: ok for k, _, _, ok in rl.check(ENTRY, self.a)}
        self.assertEqual(rows, {"started_at": True, "worker_done_at": True, "shown_at": False, "model": True})


def t(hm: str) -> str:
    return f"2027-01-01T{hm}+09:00"


def work(name, start, done, shown, estimates, **kw):
    e = {"id": name, "item": 727, "agent_role": "工兵", "work_type": "資料の直し", "request_ts": name, "estimates": estimates, **kw}
    a = {"model": "model-a", "started_at": t(start), "worker_done_at": t(done), "shown_at": t(shown) if shown else rl.MISSING}
    a["processing_secs"] = rl.processing_secs(e, rl.parse_ts(a["started_at"]), rl.parse_ts(a["worker_done_at"]))
    return e, a


class HandCalculationTest(unittest.TestCase):
    """アイテム727の形＋待ち・見込みの更新を含む架空の例。期待値はすべて手計算。"""

    def pairs(self):
        # A（727の形）: 当初 15:37（15:29:44 に提示）→ 更新 15:45。提示 15:32:28 → 当初比 -272秒、更新比 -752秒
        a = work("A", "15:27:27", "15:31:41", "15:32:28", [
            {"said_at": t("15:27:42"), "due": t("23:59:59"), "formal_only": True},
            {"said_at": t("15:29:44"), "due": t("15:37:00")},
            {"said_at": t("15:30:12"), "due": t("15:45:00")}], waits=[])
        # B: 着手〜完了 40分のうち待ち 20分 → 処理 1200秒。分の当初 15分 → +300秒（+33%）。提示 10:45 は当初 10:30 比 +900秒
        b = work("B", "10:00:00", "10:40:00", "10:45:00", [
            {"said_at": t("10:00:00"), "minutes": 15}, {"said_at": t("10:00:00"), "due": t("10:30:00")},
            {"said_at": t("10:20:00"), "minutes": 30}, {"said_at": t("10:20:00"), "due": t("10:50:00")}],
            waits=[{"from": t("10:10:00"), "to": t("10:30:00")}])
        # C: 提示が不明、waits の欄も無い → 提示も処理も未計測
        c = work("C", "11:00:00", "11:05:00", None, [
            {"said_at": t("11:00:00"), "minutes": 10}, {"said_at": t("11:00:00"), "due": t("11:10:00")}])
        return [a, b, c]

    def test_summary_matches_hand_calculation(self):
        [s] = rl.summary(self.pairs())
        self.assertEqual(s["total"], 3)
        # 提示: A 272秒（62%）と B 900秒（+900 / 1800秒 = 50%）→ 中央値 586秒・56%、計測率 2/3
        self.assertEqual(s["shown"], {"n": 2, "rate_pct": 67, "median_abs_secs": 586, "median_abs_pct": 56})
        # 処理: B だけ → 300秒・33%、計測率 1/3
        self.assertEqual(s["proc"], {"n": 1, "rate_pct": 33, "median_abs_secs": 300, "median_abs_pct": 33})

    def test_row_without_estimate_is_counted_as_unmeasured(self):
        # D: 実績はそろっているが見込みが無い行。読み込みは止まらず、全件数と計測率の分母に入り、中央値には入らない
        d = work("D", "12:00:00", "12:05:00", "12:06:00", [], waits=[], cause=["no_estimate"])
        pairs = [*self.pairs(), d]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "entries.jsonl"
            p.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e, _ in pairs), encoding="utf-8")
            loaded = rl.load_entries(p)
        [s] = rl.summary(zip(loaded, [a for _, a in pairs]))
        self.assertEqual(s["total"], 4)
        # 提示: 272秒（62%）と 900秒（50%）の 2/4。処理: 300秒（33%）の 1/4
        self.assertEqual(s["shown"], {"n": 2, "rate_pct": 50, "median_abs_secs": 586, "median_abs_pct": 56})
        self.assertEqual(s["proc"], {"n": 1, "rate_pct": 25, "median_abs_secs": 300, "median_abs_pct": 33})

    def test_initial_and_latest_are_separate(self):
        a, b, c = rl.works(self.pairs())
        self.assertEqual((a["shown"]["initial"]["diff_secs"], a["shown"]["latest"]["diff_secs"]), (-272, -752))
        self.assertIsNone(a["proc"]["initial"])
        self.assertEqual((b["processing_secs"], b["proc"]["initial"]["diff_secs"], b["proc"]["latest"]["diff_secs"]), (1200, 300, -600))
        self.assertIsNone(c["processing_secs"])

    def test_same_thread_is_split_by_first_request_ts(self):
        a, b, _ = self.pairs()
        merged = rl.works([({**a[0], "request_ts": "1.0"}, a[1]), ({**b[0], "request_ts": "1.0"}, b[1])])
        split = rl.works([({**a[0], "request_ts": "1.0", "thread_ts": "0.5"}, a[1]),
                          ({**b[0], "request_ts": "2.0", "thread_ts": "0.5"}, b[1])])
        self.assertEqual((len(merged), len(split)), (1, 2))

    def test_rerun_keeps_initial_and_other_request_is_separate(self):
        a = work("A", "15:00:00", "15:05:00", "15:06:00", [{"said_at": t("15:00:00"), "due": t("15:10:00")}], waits=[])
        b = work("B", "16:00:00", "16:05:00", "16:06:00", [{"said_at": t("16:00:00"), "due": t("16:30:00")}], waits=[])
        first = ({**a[0], "request_ts": "1798700000.000001", "run": {"id": "ctx_a"}}, a[1])
        rerun = ({**b[0], "request_ts": "1798700000.000001", "run": {"id": "ctx_rerun"}}, b[1])
        [w] = rl.works([rerun, first])  # 並びが逆でも当初は先に出した方
        self.assertEqual((w["shown"]["initial"]["due"], w["shown"]["latest"]["due"]), (t("15:10:00"), t("16:30:00")))
        other = ({**rerun[0], "request_ts": "1798700000.000002"}, rerun[1])
        self.assertEqual([x["shown"]["initial"]["due"] for x in rl.works([first, other])], [t("15:10:00"), t("16:30:00")])

    def test_request_key_has_one_form_shared_with_table(self):
        keys = [rl.request_key(e) for e in (
            {"request_ts": "1798700000.5"}, {"request_ts": 1798700000.5},
            {"requested_at": "2026-12-31T15:53:20.500+09:00"}, {"requested_at": "2026-12-31T06:53:20.500Z"})]
        self.assertEqual(set(keys), {"1798700000.500000"})
        sql = (Path(__file__).resolve().parents[2] / "apps/jarvis-dashboard/supabase/migrations/20270101125808_report_log_table.sql").read_text(encoding="utf-8")
        pattern = re.search(r"request_ts ~ '([^']+)'", sql).group(1)
        self.assertRegex(keys[0], pattern)
        self.assertIsNone(rl.request_key({"request_ts": "NaN"}))
        self.assertIsNone(rl.request_key({}))

    def test_shown_stops_at_next_request(self):
        first = {**ENTRY, "request_ts": None, "requested_at": t("14:55:00")}
        second = {**ENTRY, "id": "x2", "requested_at": t("15:02:00")}
        until = rl.next_request(first, [first, second])
        self.assertEqual(until, rl.parse_ts(t("15:02:00")))
        a = rl.actual_for(first, run=fake_run, models_of=lambda *x: None, until=until)
        self.assertEqual(a["shown_at"], rl.MISSING)


class SessionModelsTest(unittest.TestCase):
    def _write(self, d: Path, name: str, first_user: str, replies: list[tuple[str, str, str]]):
        lines = [json.dumps({"type": "user", "message": {"role": "user", "content": first_user}})]
        for mid, model, ts in replies:
            lines.append(json.dumps({"type": "assistant", "timestamp": ts, "message": {"id": mid, "role": "assistant", "model": model}}))
            lines.append(json.dumps({"type": "assistant", "timestamp": ts, "message": {"id": mid, "role": "assistant", "model": model}}))
        (d / name).write_text("\n".join(lines), encoding="utf-8")

    def test_only_worker_session_and_window(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            self._write(d, "w.jsonl", "Dispatch ctx_x1 task", [("m1", "model-a", "2027-01-01T06:01:00Z"), ("m2", "model-b", "2027-01-01T06:03:00Z"),
                                                              ("m3", "model-c", "2027-01-01T07:00:00Z")])
            # 別のセッションが途中で同じ ID に触れても数えない
            self._write(d, "other.jsonl", "別の話", [("o1", "model-z", "2027-01-01T06:02:00Z")])
            (d / "other.jsonl").write_text((d / "other.jsonl").read_text() + "\nctx_x1", encoding="utf-8")
            s, u = rl.parse_ts("2027-01-01T06:00:00Z"), rl.parse_ts("2027-01-01T06:04:00Z")
            self.assertEqual(rl.session_models("ctx_x1", None, u, d), {"model-a": 1, "model-b": 1})
            self.assertIsNone(rl.session_models("ctx_nothing", s, u, d))
            self.assertIsNone(rl.session_models("ctx_x1", s, u, d / "missing"))


class WriteTest(unittest.TestCase):
    ENV = {"JARVIS_SUPABASE_URL": "https://x.example.invalid/", "JARVIS_SUPABASE_ANON_KEY": "anon-k",
           "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "service-k", "JARVIS_DASHBOARD_LOGIN_EMAIL": "b@example.invalid",
           "JARVIS_DASHBOARD_PASSWORD": "pw"}

    def test_writes_with_bot_login_only(self):
        calls = []

        def post(url, body, headers):
            calls.append((url, body, headers))
            return (200, '{"access_token": "t"}') if "/auth/" in url else (201, "")

        rl.write_row({"item": 1}, self.ENV, post)
        url, body, headers = calls[1]
        self.assertEqual((url, body), ("https://x.example.invalid/rest/v1/report_log", {"item": 1}))
        self.assertEqual(headers, {"apikey": "anon-k", "Authorization": "Bearer t", "Prefer": "return=minimal"})
        self.assertNotIn("service-k", str(calls))

    def test_failure_does_not_show_secrets(self):
        with self.assertRaises(SystemExit) as c:
            rl.write_row({}, self.ENV, lambda *a: (400, "invalid"))
        self.assertNotIn("pw", str(c.exception))


class EntriesTest(unittest.TestCase):
    def test_unknown_cause_is_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "entries.jsonl"
            p.write_text(json.dumps({"id": "x", "cause": ["laziness"]}) + "\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                rl.load_entries(p)
            p.write_text(json.dumps({"id": "x", "cause": ["wait", "retry"]}) + "\n\n", encoding="utf-8")
            self.assertEqual(len(rl.load_entries(p)), 1)

    def test_parse_ts_forms(self):
        a = rl.parse_ts(START_MS)
        self.assertEqual(a, rl.parse_ts("2027-01-01 06:00:00"))
        self.assertEqual(a, rl.parse_ts("2027-01-01T15:00:00+09:00"))
        self.assertIsNone(rl.parse_ts("not a time"))
        self.assertEqual(rl.mmss(-272), "-4分32秒")
        self.assertEqual(rl.mmss(None), rl.MISSING)


if __name__ == "__main__":
    unittest.main()

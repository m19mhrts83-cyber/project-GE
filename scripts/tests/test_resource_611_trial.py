"""611 試運転（scripts/jarvis_resource_611_trial.py）。架空データだけで確かめる。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ai_usage_cli  # noqa: E402
import jarvis_resource_611_trial as t  # noqa: E402

NOW = t.now_jst("2026-12-26T10:00:00+09:00")


def run(**kw):
    return t.run_trial(NOW, kw.pop("env", {}), **kw)


def by_id(result):
    return {r["id"]: r for r in result["table"]}


class TrialTests(unittest.TestCase):
    def test_sample_proposes_cut_only_for_daily_ai_employee_on_tight_quota(self):
        r = run(sample=True)
        rows = by_id(r)
        self.assertEqual(rows["901"]["proposal"], "減")
        self.assertEqual(rows["902"]["proposal"], "据置")
        self.assertEqual(rows["903"]["proposal"], "据置")
        self.assertIn("AI を使わない", rows["903"]["reason"])
        self.assertEqual(r["status"], "ok")
        self.assertIn("901", r["consult_text"])

    def test_reviews_drive_up_and_down(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.json"
            p.write_text(json.dumps({"901": "足りない", "902": "動きすぎ", "903": "知らない語"}), encoding="utf-8")
            r = run(sample=True, reviews_path=p)
        rows = by_id(r)
        self.assertEqual(rows["901"]["proposal"], "据置")  # 足りないが枠が逼迫
        self.assertEqual(rows["902"]["proposal"], "減")
        self.assertTrue(any("無視" in g for g in r["gaps"]))

    def test_usage_unreadable_is_failed_and_proposes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            team = Path(d) / "team.json"
            team.write_text(json.dumps({"agents": [{"id": "901", "name": "x", "status": "運用", "path": "p",
                                                    "tool_assigned": "codex", "schedule": "毎日"}]}),
                            encoding="utf-8")
            r = run(usage_path=Path(d) / "none.json", team_json=team, hub=Path(d), activity_paths=[], decisions_reader=lambda: ([], None))
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["summary"]["proposals"], {"減": 0, "増": 0, "据置": 1})
        self.assertIsNone(r["consult_text"])

    def test_stale_or_reset_passed_value_is_unknown(self):
        rows = t.quota_rows({"claude": {"weekly": {"used_percent": 99, "resets_at_ts": NOW.timestamp() - 1}},
                             "codex": {"weekly": {"used_percent": 99}, "age_min": 999}}, NOW)
        self.assertEqual([q["level"] for q in rows], ["unknown"] * 4)

    def _cursor_run(self, *, live_ok=False, record_days=None):
        """ai-usage と同じ読み方（read_cursor_monthly）で Cursor の値を作り、試運転に渡す。"""
        def live():
            if not live_ok:
                raise RuntimeError("キーチェーンに Cursor ログインなし")
            return {"used_percent": 95, "resets_at_ts": NOW.timestamp() + 86400}

        with tempfile.TemporaryDirectory() as d:
            record = Path(d) / "cursor.json"
            if record_days is not None:
                seen = NOW - t.timedelta(days=record_days)
                record.write_text(json.dumps({"total_pct_used": 95, "billing_cycle_end": "2027-01-06",
                                              "auto_fetched_at": seen.strftime("%Y-%m-%dT%H:%M:%S%z")}),
                                  encoding="utf-8")
            try:
                cursor = ai_usage_cli.read_cursor_monthly(NOW.timestamp(), live=live, path=str(record))
            except RuntimeError as e:
                cursor = {"error": str(e)}
            usage = {k: {"weekly": {"used_percent": 10}, "age_min": 1} for k in ("claude", "codex")}
            usage["antigravity"] = {"buckets": [{"window": "weekly", "used_percent": 0}], "age_min": 0}
            usage["cursor"] = cursor
            (Path(d) / "u.json").write_text(json.dumps(usage), encoding="utf-8")
            team = Path(d) / "team.json"
            team.write_text(json.dumps({"agents": [{"id": "901", "name": "x", "status": "運用", "path": "p",
                                                    "tool_assigned": "jarvis", "schedule": "毎日"}]}),
                            encoding="utf-8")
            (Path(d) / "p").mkdir()
            (Path(d) / "p" / "flow.json").write_text(json.dumps({"nodes": [{"actor": "AI"}]}), encoding="utf-8")
            act = Path(d) / "act.json"
            act.write_text(json.dumps({"generated_at": NOW.isoformat(), "agents": []}), encoding="utf-8")
            return run(usage_path=Path(d) / "u.json", team_json=team, hub=Path(d), activity_paths=[act],
                       decisions_reader=lambda: ([], None))

    def test_cursor_live_value_drives_proposal(self):
        r = self._cursor_run(live_ok=True)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(by_id(r)["901"]["proposal"], "減")
        self.assertNotIn("の記録", r["ops_text"])

    def test_cursor_record_2days_is_ok_but_reference_only(self):
        r = self._cursor_run(record_days=2)
        self.assertEqual(r["status"], "ok")
        self.assertIn("Cursor 月: 95%（2日前の記録） 逼迫・参考値", r["ops_text"])
        self.assertEqual(by_id(r)["901"]["proposal"], "据置")
        self.assertIn("参考値", by_id(r)["901"]["reason"])

    def test_cursor_record_10days_is_partial(self):
        r = self._cursor_run(record_days=10)
        self.assertEqual(r["status"], "partial")
        self.assertIn("Cursor 月: 95%（10日前の記録） 不明・古い値", r["ops_text"])
        self.assertEqual(by_id(r)["901"]["proposal"], "据置")

    def test_cursor_without_record_is_partial(self):
        r = self._cursor_run()
        self.assertEqual(r["status"], "partial")
        self.assertIn("Cursor 月: — 不明", r["ops_text"])
        self.assertEqual(by_id(r)["901"]["proposal"], "据置")

    def test_cursor_record_8days_boundary(self):
        for age, ref in ((8 * 1440, True), (8 * 1440 + 1, False)):
            q = t.quota_rows({"cursor": {"monthly": {"used_percent": 50}, "age_min": age}}, NOW)[2]
            self.assertEqual(q["reference"], ref)

    def test_unreadable_decisions_are_unconfirmed_and_hold_everyone(self):
        with tempfile.TemporaryDirectory() as d:
            team = Path(d) / "team.json"
            team.write_text(json.dumps({"agents": [{"id": "901", "name": "x", "status": "運用", "path": "p",
                                                    "tool_assigned": "codex", "schedule": "毎日"}]}),
                            encoding="utf-8")
            usage = Path(d) / "u.json"
            usage.write_text(json.dumps({"codex": {"weekly": {"used_percent": 95}}}), encoding="utf-8")
            (Path(d) / "p").mkdir()
            (Path(d) / "p" / "flow.json").write_text(json.dumps({"nodes": [{"actor": "AI"}]}), encoding="utf-8")
            r = run(usage_path=usage, team_json=team, hub=Path(d), activity_paths=[],
                    decisions_reader=lambda: (None, "HTTP 500"))
        self.assertEqual(r["status"], "partial")
        self.assertEqual(by_id(r)["901"]["proposal"], "据置")
        self.assertIn("未確認", by_id(r)["901"]["reason"])
        self.assertFalse(r["decisions"]["read"])
        self.assertTrue(any("判断の記録が読めない" in g for g in r["gaps"]))

    def test_reviews_from_decision_rows(self):
        def row(i, emp, word, at="2026-12-25T00:00:00+00:00", scope=None, action="decide"):
            return {"id": i, "surface": "agent_review", "action": action, "employee": emp, "final_text": word,
                    "decided_at": at, "payload": {"scope": scope} if scope else {}}

        words, ids, bad = t.reviews_from_rows([
            row(2, "901", "意図OK"), row(1, "901", "動きすぎ"),
            row(3, "902_架空係", "足りない。朝も"),
            row(4, "903", "動きすぎ", at="2026-12-01T00:00:00+00:00"),
            row(5, "904", "動きすぎ", at="2026-12-01T00:00:00+00:00", scope="standing"),
            row(6, "905", "動きすぎ", action="skipped"),
            row(7, "906", "知らない語"),
        ], NOW)
        self.assertEqual(words, {"901": "意図OK", "902": "足りない", "904": "動きすぎ"})
        self.assertEqual(ids["901"], 2)
        self.assertEqual(bad, 1)

    def test_weekly_slack_text_and_memo_row_stay_local(self):
        with tempfile.TemporaryDirectory() as d:
            r = run(sample=True)
            t.save_run(r, Path(d))
            base = Path(d) / "runs" / r["run_id"]
            row = json.loads(Path(f"{base}.sync_meta.json").read_text(encoding="utf-8"))
            slack = Path(f"{base}.slack.txt").read_text(encoding="utf-8")
        self.assertEqual(row["key"], "resource_611_weekly_memo")
        self.assertEqual(json.loads(row["value"])["changes"], [{"id": "901", "proposal": "減"}])
        self.assertIn("#ops（毎週・未送信）", slack)

    def test_runtime_ai_from_flow_json(self):
        with tempfile.TemporaryDirectory() as d:
            hub = Path(d)
            for name, actors in (("ai", ["AI", "人"]), ("no", ["プログラム"]), ("un", ["未確認"])):
                (hub / name).mkdir()
                (hub / name / "flow.json").write_text(json.dumps({"nodes": [{"actor": a} for a in actors]}),
                                                      encoding="utf-8")
            got = [t.runtime_ai_of(n, hub) for n in ("ai", "no", "un", "missing")]
        self.assertEqual(got, ["yes", "no", "unknown", "unknown"])

    def test_stop_switch_and_state_files(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            off = run(env={"JARVIS_RESOURCE_611_DISABLE": "1"})
            self.assertEqual(off["status"], "skipped_disabled")
            r = run(sample=True)
            t.save_run(r, state)
            self.assertTrue((state / "runs" / f"{r['run_id']}.md").is_file())
            self.assertFalse((state / "latest.json").exists())  # 見本は直近にしない

    def test_cli_sample_never_calls_outside(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(t.subprocess, "run") as sp:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = t.main(["trial", "--sample", "--state-dir", d])
        self.assertEqual(code, 0)
        sp.assert_not_called()


if __name__ == "__main__":
    unittest.main()

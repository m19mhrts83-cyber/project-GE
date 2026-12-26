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

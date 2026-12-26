"""817 UIUX磨き係の試運転と flow.json の照合（AI・外部・Slack・Supabase は呼ばない）。"""
import ast
import hashlib
import json
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_uiux_817 as m  # noqa: E402
import jarvis_uiux_week as week  # noqa: E402

FLOW = m.FLOW
ACTORS = {"人", "AI", "プログラム", "外部サービス"}
FIELDS = ("executor", "trigger", "input", "process", "output", "success", "failure", "implementation", "evidence")
MONDAY, WEDNESDAY, SUNDAY = date(2026, 12, 21), date(2026, 12, 23), date(2026, 12, 27)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Run817Test(unittest.TestCase):
    def run817(self, d, st, **kw):
        return m.run(d, dry_run=True, state_dir=Path(st), **kw)

    def test_dry_run_writes_only_state_dir_and_not_the_scorecard(self):
        before = sha(week.SCORECARD)
        with tempfile.TemporaryDirectory() as st:
            rec = self.run817(WEDNESDAY, st)
            self.assertEqual(set(rec["writes"].values()), {0})
            self.assertEqual(sha(week.SCORECARD), before)
            self.assertTrue((Path(st) / "latest.json").is_file())
            self.assertTrue((Path(st) / "report_draft.txt").is_file())
            self.assertIn("送っていません", (Path(st) / "report_draft.txt").read_text(encoding="utf-8"))
            self.assertEqual([s["node"] for s in rec["steps"]], [f"n{i:02d}" for i in range(1, 15)])

    def test_real_run_is_refused(self):
        with self.assertRaises(SystemExit):
            m.run(WEDNESDAY, dry_run=False)

    def test_morning_record_goes_to_state_dir(self):
        before = sha(week.SCORECARD)
        with tempfile.TemporaryDirectory() as st:
            self.assertEqual(m.main(["morning", "--state-dir", st]), 0)
            rec = json.loads((Path(st) / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual((rec["mode"], rec["trigger"]), ("morning", "schedule"))
            self.assertEqual(set(rec["writes"].values()), {0})
            self.assertEqual(sha(week.SCORECARD), before)

    def test_big_is_three_screens_or_a_new_part(self):
        self.assertFalse(m.is_big(2, False))
        self.assertTrue(m.is_big(3, False))
        self.assertTrue(m.is_big(1, True))

    def test_sunday_report_uses_that_sunday_and_never_shows_zero_when_missing(self):
        data = week.load(week.SCORECARD)
        data["evaluations"] = [dict(data["evaluations"][-1], date="2026-12-20")]
        self.assertIn("12/20", m.sunday_report(date(2026, 12, 25), data))
        self.assertIn("記録がありません", m.sunday_report(date(2027, 1, 1), data))

    def test_weekday_picks_app_and_sunday_is_rescore(self):
        with tempfile.TemporaryDirectory() as st:
            by = {s["node"]: s for s in self.run817(WEDNESDAY, st)["steps"]}
            self.assertEqual(by["n02"]["app"], "loopware")          # 水曜
            self.assertEqual(by["n10"]["status"], "skip")
            self.assertEqual(by["n03"]["status"], "ok")
            by = {s["node"]: s for s in self.run817(SUNDAY, st)["steps"]}
            self.assertEqual(by["n02"]["mode"], "rescore")
            self.assertEqual(by["n10"]["status"], "ok")
            self.assertIn("平均", by["n10"]["table"])

    def test_monday_only_steps_are_skipped_in_dry_run_and_never_ok(self):
        with tempfile.TemporaryDirectory() as st:
            for d in (MONDAY, WEDNESDAY):
                by = {s["node"]: s for s in self.run817(d, st)["steps"]}
                for n in ("n11", "n12", "n13"):
                    self.assertEqual(by[n]["status"], "skip", n)    # Slack・Web・提案は読まない

    def test_unreadable_scorecard_is_failed_not_empty(self):
        with tempfile.TemporaryDirectory() as st:
            rec = self.run817(WEDNESDAY, st, scorecard=Path(st) / "nope.json")
            self.assertEqual(rec["result"], "failed")
            self.assertNotIn("n07", [s["node"] for s in rec["steps"]])

    def test_unreadable_standards_are_partial_not_zero(self):
        with tempfile.TemporaryDirectory() as st:
            rec = self.run817(WEDNESDAY, st, decisions=Path(st) / "none.json")
            n14 = {s["node"]: s for s in rec["steps"]}["n14"]
            self.assertEqual(n14["status"], "partial")
            self.assertIsNone(n14["decisions"])
            self.assertEqual(rec["result"], "partial")
            n14 = m.load_standards(Path(st) / "none.md", Path(st) / "none.json")
            self.assertIsNone(n14["rules"])

    def test_decision_copy_with_error_status_is_not_zero(self):
        with tempfile.TemporaryDirectory() as st:
            p = Path(st) / "d.json"
            p.write_text(json.dumps({"status": "error"}))
            self.assertIsNone(m.load_standards(m.TASTE, p)["decisions"])
            p.write_text(json.dumps({"status": "ok", "by_agent": {"817": [{"decision_id": "x"}]}}))
            self.assertEqual(m.load_standards(m.TASTE, p)["decisions"], 1)

    def test_module_has_no_network_or_process_calls(self):
        tree = ast.parse(Path(m.__file__).read_text(encoding="utf-8"))
        names = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                names.add((n.module or "").split(".")[0])
        self.assertFalse(names & {"requests", "urllib", "subprocess", "http", "socket", "supabase", "jarvis_uiux_loop"})

    def test_secret_like_text_is_not_put_in_draft(self):
        text = "x sk-abcdefghijklmnop"
        self.assertTrue(m.SECRET_RE.search(text))


class FlowJsonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flow = json.loads(FLOW.read_text(encoding="utf-8"))

    def test_nodes_are_filled_and_numbered(self):
        nodes = self.flow["nodes"]
        self.assertEqual([n["number"] for n in nodes], list(range(1, len(nodes) + 1)))
        self.assertEqual(len(nodes), 14)
        for n in nodes:
            self.assertIn(n["actor"], ACTORS)
            for f in FIELDS:
                self.assertTrue(str(n.get(f, "")).strip(), f"{n['id']} {f}")
            self.assertRegex(n["confirmed"], r"^(確定|仮置き|未決)", n["id"])
            self.assertNotEqual(n["evidence"], "")

    def test_edges_point_to_real_nodes_and_have_a_mark(self):
        ids = {n["id"] for n in self.flow["nodes"]}
        for e in self.flow["edges"]:
            self.assertIn(e["from"], ids)
            self.assertIn(e["to"], ids)
            self.assertIn(e["status"], ("確定", "仮置き", "未決"))
        # 基準を読む工程を必ず通ってからテーマを選ぶ
        self.assertFalse([e for e in self.flow["edges"] if e["to"] == "n02" and e["from"] in ("n01", "n11")])
        self.assertIn(("n14", "n02"), {(e["from"], e["to"]) for e in self.flow["edges"]})

    def test_every_undecided_node_names_a_question_that_exists(self):
        qs = {u["id"] for u in self.flow["unconfirmed"]}
        for n in self.flow["nodes"]:
            if n["confirmed"].startswith("未決"):
                refs = set(re.findall(r"U\d+", n["confirmed"]))
                self.assertTrue(refs and refs <= qs, n["id"])
        self.assertTrue({"D3", "D4", "D5", "D6"} <= {d["id"] for d in self.flow["decided"]})
        self.assertFalse({"U6", "U7", "U8", "U9"} & qs)

    def test_trial_nodes_match_the_script(self):
        steps = {f"n{i:02d}" for i in range(1, 15)}
        self.assertEqual({n["id"] for n in self.flow["nodes"]}, steps)
        self.assertFalse([n["id"] for n in self.flow["nodes"] if n["confirmed"].startswith("未決")])

    def test_review_html_marks_colors(self):
        h = m.review_html(self.flow)
        self.assertIn(m.COLORS["確定"][0], h)
        self.assertIn(m.COLORS["仮置き"][0], h)

    def test_no_secret_or_private_names_in_flow(self):
        body = FLOW.read_text(encoding="utf-8")
        self.assertIsNone(m.SECRET_RE.search(body))
        self.assertNotIn("/Users/", body)


if __name__ == "__main__":
    unittest.main()

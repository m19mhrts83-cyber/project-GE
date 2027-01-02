"""ミッションを締める時の結論の行と、対応表（アイテム865）。行は全部架空。ネットワーク不要。"""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_mission_index as mi  # noqa: E402
import jarvis_owner_decision_log as odl  # noqa: E402
from test_owner_decision_cli_expiry_revoke import FakeDb, row  # noqa: E402

KEY = "1700000001.000001:11:p1"
SUBJECT = "ミッション901 結論：付せんの色"
ADD = ["add", "--employee", "試験ボット", "--subject", SUBJECT, "--final-text", "青い付せんを使う", "--kind", "mission_conclusion",
       "--target-type", "mission", "--target-id", KEY, "--scope", "standing", "--relayed-by", "なし"]


def without(flag):
    i = ADD.index(flag)
    return ADD[:i] + ADD[i + 2:]


class ConclusionTest(unittest.TestCase):
    def run_cli(self, argv, rows=None):
        db, out, err = FakeDb(rows if rows is not None else []), io.StringIO(), io.StringIO()
        with mock.patch.object(odl, "_load_env_file"), mock.patch.object(odl, "supabase_client", return_value=db), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = odl.main(argv)
            except SystemExit as e:
                code = e.code
        return code, err.getvalue(), db.rows

    def test_row(self):
        code, _, rows = self.run_cli(ADD + ["--valid-from", "2027-01-04", "--valid-until", "2027-01-10", "--review-on", "2027-01-12"])
        self.assertEqual((code, len(rows)), (0, 1))
        p = rows[0]["payload"]
        self.assertEqual((p["kind"], p["relayed_by"], p["scope"], p["idem_key"]), ("mission_conclusion", "なし", "standing", f"mission:{KEY}:v1"))
        self.assertEqual((p["valid_from"], p["valid_until"]), ("2027-01-04T00:00:00+09:00", "2027-01-10T23:59:59+09:00"))
        self.assertEqual(rows[0]["review_on"], "2027-01-12")
        self.assertNotIn("prev_id", p)

    def test_missing_parts_are_refused(self):
        for argv in (without("--scope"), without("--relayed-by"), without("--target-id"), without("--target-type"), without("--kind"),
                     ADD + ["--version", "2"], ADD + ["--prev-id", "5"], ADD + ["--review-on", "来月"], ADD + ["--valid-from", "来月"]):
            code, err, rows = self.run_cli(argv)
            self.assertEqual((code, rows), (2, []), argv)
            self.assertTrue(err)

    def test_new_version_must_match_the_old_one(self):
        old = dict(target_type="mission", target_id=KEY, subject=SUBJECT)
        v2 = ADD + ["--version", "2", "--prev-id", "1", "--decided-at", "2027-01-02T00:00:00+09:00"]
        code, _, rows = self.run_cli(v2, [row(1, **old)])
        self.assertEqual((code, len(rows), rows[1]["payload"]["prev_id"], rows[1]["payload"]["idem_key"]), (0, 2, 1, f"mission:{KEY}:v2"))
        for bad in (dict(old, subject="別の題"), dict(old, target_id="1700000001.000001:11:p2"), dict(old, at="2027-01-03T00:00:00+00:00")):
            code, err, rows = self.run_cli(v2, [row(1, **bad)])
            self.assertEqual((code, len(rows)), (2, 1), err)
        self.assertEqual(self.run_cli(v2, [])[0], 2)

    def test_ordinary_rows_are_unchanged(self):
        code, _, rows = self.run_cli(["add", "--employee", "試験ボット", "--subject", "付せん", "--final-text", "青", "--scope", "once"])
        self.assertEqual(code, 0)
        self.assertEqual(set(rows[0]["payload"]), {"entry", "scope", "v", "idem_key", "outcome", "source_detail"})
        self.assertNotIn("review_on", rows[0])


class IndexTest(unittest.TestCase):
    def test_example_is_valid_and_mistakes_are_found(self):
        self.assertEqual(mi.problems(mi.EXAMPLE), [])
        for change in (lambda i: i.update(v=2), lambda i: i["missions"][0].update(no="1"), lambda i: i["missions"][0].update(state="done"),
                       lambda i: i["missions"][0].update(thread="x"), lambda i: i["missions"][1].update(no="901"),
                       lambda i: i["missions"][1].update(items=[11]), lambda i: i["missions"][1].update(items=[]),
                       lambda i: i["missions"][1].update(open_note="中身"), lambda i: i["missions"][0].update(secret=1),
                       lambda i: i["issues"].update({"1799999999.000000:1:p1": {}}), lambda i: i["issues"].update({"1700000002.000002:12:p1": {}}),
                       lambda i: i["issues"][KEY].update(review_on="来月")):
            i = copy.deepcopy(mi.EXAMPLE)
            change(i)
            self.assertTrue(mi.problems(i))

    def test_missing_conclusions(self):
        self.assertEqual(mi.missing_conclusions(mi.EXAMPLE, []), ["901"])
        self.assertEqual(mi.missing_conclusions(mi.EXAMPLE, [KEY]), [])

    def test_bad_file_is_not_written(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(odl, "supabase_client") as client, contextlib.redirect_stderr(io.StringIO()):
            f = Path(d) / "x.json"
            f.write_text(json.dumps({"v": 1, "missions": []}))
            self.assertEqual(mi.main(["--file", str(f), "--apply"]), 2)
            self.assertEqual(mi.main(["--file", str(Path(d) / "none.json"), "--apply"]), 2)
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()

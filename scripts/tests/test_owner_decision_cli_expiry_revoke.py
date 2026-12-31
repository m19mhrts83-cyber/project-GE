"""判断ログの add: 期限・条件・今回だけ／次回も・取り消し（アイテム642・648）。行は全部架空。ネットワーク不要。"""
import contextlib
import io
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_decision_hints as hints  # noqa: E402
import jarvis_owner_decision_log as odl  # noqa: E402

BASE = ["add", "--employee", "試験ボット", "--final-text", "青い付せんを使う"]
ADD = BASE + ["--subject", "付せんの色"]


class FakeTable:
    def __init__(self, db):
        self.db, self.filters, self.new, self.n = db, [], None, None

    def select(self, _cols): return self
    def order(self, *_a, **_k): return self
    def limit(self, n): self.n = n; return self
    def eq(self, k, v): self.filters.append(lambda r: r.get(k) == v); return self
    def in_(self, _k, vs): self.filters.append(lambda r: r["payload"].get("idem_key") in vs); return self
    def insert(self, rows): self.new = rows; return self

    def execute(self):
        if self.new is not None:
            for r in self.new:
                self.db.rows.append({"id": len(self.db.rows) + 1, "decided_at": "2026-12-31T00:00:00+00:00", **r})
            return mock.Mock(data=self.new)
        return mock.Mock(data=[r for r in self.db.rows if all(f(r) for f in self.filters)][: self.n])


class FakeDb:
    def __init__(self, rows): self.rows = rows
    def table(self, _name): return FakeTable(self)


def row(i, at="2026-12-01T00:00:00.123+00:00", **kw):
    return {"id": i, "decided_at": at, "surface": "orca_chat", "action": "decide", "target_type": "chat",
            "target_id": "-", "subject": "付せんの色", "ai_proposal": None, "final_text": "青", "payload": {}, **kw}


class CliTest(unittest.TestCase):
    def run_cli(self, argv, rows=None):
        db = FakeDb(rows if rows is not None else [])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(odl, "_load_env_file"), mock.patch.object(odl, "supabase_client", return_value=db), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = odl.main(argv)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue(), db.rows

    def test_scope_is_required_and_two_values(self):
        code, _, err, rows = self.run_cli(ADD)
        self.assertEqual((code, rows), (2, []))
        self.assertIn("--scope が要る", err)
        for bad in ("one_time", "next_standard", "次回基準", "next", ""):
            code, _, _, rows = self.run_cli(ADD + ["--scope", bad])
            self.assertEqual((code, rows), (2, []), bad)
        for ok in ("once", "standing"):
            code, _, _, rows = self.run_cli(ADD + ["--scope", ok])
            self.assertEqual((code, rows[0]["payload"]["scope"]), (0, ok))
            self.assertNotIn("valid_until", rows[0]["payload"])  # 言っていない期限・条件は書かない
            self.assertNotIn("condition", rows[0]["payload"])

    def test_subject_is_required(self):
        self.assertEqual(self.run_cli(BASE + ["--scope", "once"])[0], 2)

    def test_valid_until_and_condition(self):
        code, out, _, rows = self.run_cli(ADD + ["--scope", "standing", "--valid-until", "2027-01-31", "--condition", " 会議の時だけ ", "--dry-run"])
        pl = json.loads(out)["payload"]
        self.assertEqual((code, rows), (0, []))
        self.assertEqual((pl["valid_until"], pl["condition"]), ("2027-01-31T23:59:59+09:00", "会議の時だけ"))
        self.assertEqual(odl.valid_until_iso("2027-01-31T10:00Z"), "2027-01-31T10:00:00+00:00")
        for bad in ("来月まで", "2027-02-30", "2027-01-31T10:00", "1/31"):
            code, _, _, rows = self.run_cli(ADD + ["--scope", "once", "--valid-until", bad])
            self.assertEqual((code, rows), (2, []), bad)

    def test_valid_until_is_read_to_the_end_of_the_day(self):
        r = row(1, payload={"valid_until": odl.valid_until_iso("2027-01-31")})
        self.assertFalse(hints.is_dead(r, datetime(2027, 1, 31, 20, 0, tzinfo=odl.JST)))
        self.assertTrue(hints.is_dead(r, datetime(2027, 2, 1, 0, 0, tzinfo=odl.JST)))

    REVOKE = ["add", "--employee", "試験ボット", "--action", "revoke", "--final-text", "やめる", "--revoke-id"]

    def test_revoke_adds_a_row_to_the_same_case(self):
        long_q = "問い" * 3000
        original = row(1, surface="orca_item", action="answer", target_type="item", target_id="7", ai_proposal=long_q)
        before = json.dumps(original)
        code, _, _, rows = self.run_cli(self.REVOKE + ["1"], [original])
        self.assertEqual((code, len(rows)), (0, 2))
        self.assertEqual(json.dumps(rows[0]), before)  # 元の行は変えない
        r = rows[1]
        self.assertEqual([r[k] for k in ("action", "surface", "target_type", "target_id", "subject", "ai_proposal", "final_text")],
                         ["revoke", "orca_item", "item", "7", "付せんの色", long_q, "やめる"])
        self.assertEqual(r["payload"]["revokes"], 1)
        self.assertEqual(len(self.run_cli(self.REVOKE + ["1"], rows)[3]), 2)  # 二度目は足さない

    def test_revoke_refuses_wrong_targets(self):
        old, new = row(1), row(2, at="2026-12-05T00:00:00+00:00")
        code, _, err, rows = self.run_cli(self.REVOKE + ["1"], [old, new])
        self.assertEqual((code, len(rows)), (2, 2))
        self.assertIn("ID 2", err)
        self.assertEqual(self.run_cli(self.REVOKE + ["2"], [old, new])[0], 0)
        for rows0, i in (([], 9), ([row(1, action="revoke")], 1), ([row(1, action="rule_accept")], 1), ([row(1, at="2099-01-01T00:00:00+00:00")], 1)):
            code, _, _, rows = self.run_cli(self.REVOKE + [str(i)], list(rows0))
            self.assertEqual((code, len(rows)), (2, len(rows0)))
        # 同じアイテムの別の問いは、別の件
        a = row(1, surface="orca_item", target_id="7", ai_proposal="問い1")
        b = row(2, at="2026-12-05T00:00:00+00:00", surface="orca_item", target_id="7", ai_proposal="問い2")
        self.assertEqual(self.run_cli(self.REVOKE + ["1"], [a, b])[0], 0)

    def test_revoke_needs_both_flags(self):
        self.assertEqual(self.run_cli(self.REVOKE[:-1])[0], 2)
        self.assertEqual(self.run_cli(ADD + ["--scope", "once", "--revoke-id", "1"], [row(1)])[0], 2)
        self.assertEqual(self.run_cli(self.REVOKE + ["1", "--condition", "x"], [row(1)])[0], 2)

    def test_hints_drop_the_revoked_decision(self):
        now = datetime(2026, 12, 31, 12, 0, tzinfo=odl.JST)
        rows = [row(1, payload={"scope": "standing"})]
        self.assertEqual([u.row_id for u in hints.find_similar(rows, "付せんの色", [], now=now)], [1])
        rows = self.run_cli(self.REVOKE + ["1"], rows)[3]
        self.assertEqual(hints.find_similar(rows, "付せんの色", [], now=now), [])


if __name__ == "__main__":
    unittest.main()

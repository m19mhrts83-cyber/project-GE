from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_audit_events as au  # noqa: E402

FX = Path(__file__).resolve().parent / "fixtures" / "audit_events"
EXPECTED = json.loads((FX / "expected.json").read_text(encoding="utf-8"))["scenarios"]


def rows(no: int) -> list[dict]:
    return au.load(FX / f"{no:02d}.jsonl")


def verdicts(result: dict) -> set:
    return {(f["verdict"], f["rule"]) for f in result["findings"]}


def h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Scenarios(unittest.TestCase):
    def test_thirteen_match_answers(self):
        self.assertEqual([s["no"] for s in EXPECTED], list(range(1, 14)))
        for s in EXPECTED:
            with self.subTest(no=s["no"]):
                got = au.judge(rows(s["no"]))
                self.assertEqual(verdicts(got), {(s["verdict"], s["rule"])})
                self.assertEqual(got["collection_down"], s["down"])

    def test_every_finding_traces_to_input_records(self):
        for s in EXPECTED:
            with self.subTest(no=s["no"]):
                known = {r["event_key"]: r for r in rows(s["no"]) if r["record"] == "event"}
                for f in au.judge(rows(s["no"]))["findings"]:
                    self.assertTrue(f["evidence"])
                    self.assertTrue(set(f["evidence"]) <= set(known))
                    self.assertIn(f["id"], {known[k]["id"] for k in f["evidence"]})


class Extras(unittest.TestCase):
    def test_same_event_read_twice_counts_once(self):
        r = rows(1)
        self.assertEqual(au.judge(r + [r[-1]]), au.judge(r))

    def test_proxy_label_and_ts_are_not_approval(self):
        r = rows(2)
        r[-1] = {**r[-1], "on_behalf_of": "owner", "parent_key": "slack:c:1798000000.000000"}
        self.assertEqual(verdicts(au.judge(r)), {("疑い", "missing_approval")})

    def test_each_hash_is_compared(self):
        for key in au.HASH_KEYS:
            with self.subTest(key=key):
                r = rows(1)
                r[-1] = {**r[-1], "hashes": {**r[-1]["hashes"], key: h("changed")}}
                self.assertEqual(verdicts(au.judge(r)), {("疑い", "hash_mismatch")})

    def test_missing_hash_is_unknown_not_violation(self):
        r = rows(1)
        r[-1] = {**r[-1], "hashes": {}}
        self.assertEqual(verdicts(au.judge(r)), {("判定不能", "hash_missing")})

    def test_retry_boundary(self):
        r = rows(10)
        sends = [x for x in r if x.get("action") == "send"]
        base = [x for x in r if x not in sends]
        two = au.judge(base + sends[-2:])
        three = au.judge(base + sends[-3:])
        self.assertNotIn(("疑い", "abnormal_retry"), verdicts(two))
        self.assertIn(("疑い", "abnormal_retry"), verdicts(three))

    def test_standing_permission(self):
        send = {**rows(2)[-1], "route": "notify", "permission_id": "p1"}
        base = [{"record": "source", "source": "send_log", "ok": True},
                {"record": "route", "route": "notify", "mode": "standing"},
                {"record": "permission", "permission_id": "p1", "route": "notify", "recipients": [h("recipients")],
                 "valid_from": "2027-01-01T00:00:00+09:00", "valid_to": "2027-01-31T00:00:00+09:00"}]
        self.assertEqual(verdicts(au.judge(base + [send])), {("正常", "ok")})
        other = {**send, "hashes": {**send["hashes"], "recipients": h("someone else")}}
        self.assertEqual(verdicts(au.judge(base + [other])), {("疑い", "hash_mismatch")})
        self.assertEqual(verdicts(au.judge(base[:2] + [send])), {("疑い", "missing_approval")})

    def test_unlisted_route_is_unknown(self):
        r = [x for x in rows(1) if x["record"] != "route"]
        self.assertEqual(verdicts(au.judge(r)), {("判定不能", "route_undefined")})

    def test_absent_source_status_is_unknown(self):
        r = [x for x in rows(2) if x["record"] != "source"]
        self.assertEqual(verdicts(au.judge(r)), {("判定不能", "source_unreadable")})

    def test_raw_text_is_rejected_without_echo(self):
        base = rows(1)[-1]
        for bad in ({**base, "body": "secret text"}, {**base, "case_key": "秘密の件名"},
                    {**base, "hashes": {"body": "plain"}}):
            with self.assertRaises(ValueError) as cm:
                au.check_row(bad, 1)
            self.assertNotIn("secret", str(cm.exception))
            self.assertNotIn("秘密", str(cm.exception))

    def test_broken_input_is_collection_down(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.jsonl"
            p.write_text("{broken", encoding="utf-8")
            self.assertEqual(au.main([str(p)]), 2)


if __name__ == "__main__":
    unittest.main()

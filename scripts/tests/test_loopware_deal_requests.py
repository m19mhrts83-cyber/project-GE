#!/usr/bin/env python3
"""loopware_deal_requests.py の純粋な部品（ネットワーク不要・架空の物件）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import loopware_deal_requests as m  # noqa: E402


class DraftResultTests(unittest.TestCase):
    def test_keeps_only_draft_and_marks_unsent(self):
        r = m.draft_result({"to": "agent@example.com", "subject": "物件資料のご依頼（見本）", "body": "本文", "inquiry_channel": "agent_email", "secret": "x"})
        self.assertEqual(r["to"], "agent@example.com")
        self.assertFalse(r["sent"])
        self.assertEqual(r["made_by"], "program:build_preview")
        self.assertNotIn("secret", r)

    def test_not_applicable_has_note(self):
        r = m.draft_result({"subject": "s", "body": "b", "inquiry_channel": "not_applicable"})
        self.assertIn("対象外", r["note"])


class ValidateResearchTests(unittest.TestCase):
    ok = {"verdict": "go_view", "summary": "見本の結論", "points": ["道路付けを見る"], "sources": ["https://example.com/a"]}

    def test_ok(self):
        self.assertEqual(m.validate_research(self.ok), (True, ""))

    def test_requires_verdict_summary_sources(self):
        self.assertFalse(m.validate_research({**self.ok, "verdict": "maybe"})[0])
        self.assertFalse(m.validate_research({**self.ok, "summary": " "})[0])
        self.assertFalse(m.validate_research({**self.ok, "sources": []})[0])
        self.assertFalse(m.validate_research({**self.ok, "points": "x"})[0])
        self.assertFalse(m.validate_research(["x"])[0])


class BriefTests(unittest.TestCase):
    def test_brief_has_deal_and_return_format(self):
        b = m.research_brief(
            {"id": "req-1", "deal_id": "d-1", "kind": "deep_research", "note": None},
            {"id": "d-1", "title": "見本物件", "price_man": 100, "summary_json": {"grok": {"location": "見本町"}}},
        )
        self.assertEqual(b["request_id"], "req-1")
        self.assertEqual(b["deal"]["summary_json"]["grok"]["location"], "見本町")
        self.assertIn("verdict", b["return_format"])
        self.assertIn("complete --id req-1", b["complete_cmd"])
        self.assertIn("公開情報だけ", b["ask"])


class FakeTable:
    """claim の「requested のときだけ更新」を確かめる最小の偽物。"""

    def __init__(self, rows):
        self.rows = rows
        self._f = {}
        self._upd = None

    def select(self, *_a):
        self._f, self._upd = {}, None
        return self

    def update(self, fields):
        self._f, self._upd = {}, fields
        return self

    def eq(self, k, v):
        self._f[k] = v
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def execute(self):
        hit = [r for r in self.rows if all(r.get(k) == v for k, v in self._f.items())]
        if self._upd is not None:
            for r in hit:
                r.update(self._upd)
        return type("R", (), {"data": [dict(r) for r in hit]})()


class FakeSb:
    def __init__(self, rows):
        self.t = FakeTable(rows)

    def table(self, _name):
        return self.t


class ClaimTests(unittest.TestCase):
    def test_claim_takes_only_requested_and_marks_in_progress(self):
        rows = [
            {"id": "a", "kind": "deep_research", "status": "requested", "attempts": 0},
            {"id": "b", "kind": "deep_research", "status": "in_progress", "attempts": 1},
            {"id": "c", "kind": "inquiry_draft", "status": "requested", "attempts": 0},
        ]
        got = m.claim(FakeSb(rows), "deep_research", "117", limit=5)
        self.assertEqual([g["id"] for g in got], ["a"])
        self.assertEqual(rows[0]["status"], "in_progress")
        self.assertEqual(rows[0]["claimed_by"], "117")
        self.assertEqual(rows[0]["attempts"], 1)
        self.assertEqual(rows[2]["status"], "requested")
        # 2回目は取る物が無い（二重に取らない）
        self.assertEqual(m.claim(FakeSb(rows), "deep_research", "other", limit=5), [])


if __name__ == "__main__":
    unittest.main()

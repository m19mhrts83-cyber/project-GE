"""jarvis_todoist_313_overdue.py の超過の絞り込みと期日移動のテスト（ネットワークなし。名前は架空）。"""
from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_todoist_313_overdue as m  # noqa: E402


def day(offset: int) -> str:
    return (m._today() + timedelta(days=offset)).isoformat()


def task(tid, offset, recurring=False):
    return {"id": tid, "content": "棚の修理", "due": {"date": day(offset), "is_recurring": recurring}}


class OverdueTests(unittest.TestCase):
    def setUp(self):
        self.tasks: list[dict] = []
        self.calls: list[tuple] = []

        def api(method, path, body=None):
            self.calls.append((method, path, body))
            return {"results": self.tasks} if method == "GET" else {}

        p = mock.patch.object(m, "_api", side_effect=api)
        p.start()
        self.addCleanup(p.stop)

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]

    def apply(self, items, dry=False):
        return m._apply(items, {r["n"] for r in items}, dry)

    def test_fetch_filters_past_due(self):
        self.tasks = [task("past", -1), task("today", 0), task("future", 3), {"id": "none", "due": None}]
        self.assertEqual([t["id"] for t in m._fetch_overdue()], ["past"])
        self.assertEqual(self.calls[0][1], "/tasks/filter?query=overdue&limit=200")

    def test_recurring_is_not_proposed(self):
        self.assertEqual([r["task_id"] for r in m._items([task("a", -3, True), task("b", -2)], 5)], ["b"])

    def test_apply_rechecks_saved_proposals(self):
        items = m._items([task(x, -3) for x in ("ok", "gone", "rec", "moved")], 5)
        self.tasks = [task("ok", -3), task("rec", -3, True), task("moved", -1)]
        results = {r["task_id"]: r.get("skip", "") for r in self.apply(items)}
        self.assertEqual(results["ok"], "")
        self.assertTrue(all(results[x] for x in ("gone", "rec", "moved")))
        self.assertEqual([c[1] for c in self.writes()], ["/comments", "/tasks/ok"])

    def test_dry_apply_writes_nothing(self):
        self.tasks = [task("a", -3)]
        with redirect_stdout(io.StringIO()):
            self.apply(m._items(self.tasks, 5), dry=True)
        self.assertEqual(self.writes(), [])


if __name__ == "__main__":
    unittest.main()

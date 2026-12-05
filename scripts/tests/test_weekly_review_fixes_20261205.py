"""314 週次レビュー 2026-12-05 の修正。"""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    stubs = {}
    for dep, attrs in (("supabase", {"create_client": None}), ("yaml", {})):
        if importlib.util.find_spec(dep) is None:
            stubs[dep] = types.SimpleNamespace(**attrs)
    with mock.patch.dict(sys.modules, stubs):
        spec.loader.exec_module(mod)
    return mod


class JournalDedupeTest(unittest.TestCase):
    def test_same_day_keeps_longer_file(self):
        mod = load("jarvis_quiet_edge_journal_sync")
        rows = [
            {"recorded_at": "2026-01-02", "char_count": 5},
            {"recorded_at": "2026-01-01", "char_count": 9},
            {"recorded_at": "2026-01-02", "char_count": 50},
        ]
        out = mod.dedupe_by_date(rows)
        self.assertEqual([(r["recorded_at"], r["char_count"]) for r in out],
                         [("2026-01-01", 9), ("2026-01-02", 50)])


class EmptyErrorListTest(unittest.TestCase):
    def test_empty_errors_is_not_an_error(self):
        mod = load("jarvis_weekly_review_314")
        self.assertFalse(mod.is_error_line('RESULT:{"ok": true, "failed": 0, "errors": []}'))
        self.assertTrue(mod.is_error_line('RESULT:{"ok": false, "errors": ["boom"]}'))
        self.assertTrue(mod.is_error_line('RESULT:{"failed": 2, "errors": []} Traceback'))


if __name__ == "__main__":
    unittest.main()

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("watch", ROOT / "scripts/jarvis_loan_consult_watch_514.py")
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)


def row(id="a", **changes):
    return {"id": id, "deal_id": None, "status": "打診中", "consulted_on": None,
            "channel": None, "next_action_due": "2026-12-12", "ask_notes": "【準備中】", **changes}


class MonitorTests(unittest.TestCase):
    def test_dates_closed_missing_and_both_contact_fields(self):
        rows = [row(), row("b", next_action_due="2026-12-13"),
                row("c", next_action_due=None, status="否決"),
                row("d", consulted_on="2026-12-11"),
                row("e", channel="電話"),
                row("f", consulted_on="2026-12-11", channel="電話", status="承認"),
                row("g", status="保留")]
        result = watch.analyze(rows, date(2026, 12, 13), ["承認", "否決", "取下げ"])
        self.assertEqual(result["consulted"], 1)
        self.assertEqual(len(result["overdue"]), 4)
        self.assertEqual(result["missing_due"], ["c"])
        self.assertEqual(result["missing_prefix"], [])

    def test_silence_and_same_count_different_rows(self):
        empty = watch.analyze([], date.today(), [])
        self.assertEqual(watch.alert(empty, None), "")
        a = watch.analyze([row()], date(2026, 12, 13), [])
        b = watch.analyze([row("b")], date(2026, 12, 13), [])
        self.assertEqual(watch.alert(a, watch.fingerprint(a)), "")
        self.assertTrue(watch.alert(b, watch.fingerprint(a)))
        self.assertLessEqual(len(watch.alert(a, None).splitlines()), 5)

    def test_draft_fails_closed(self):
        for deal in ({}, {"owner_handed_on": "2026-12-10"},
                     {"owner_handed_ref": "decision-reference"}):
            with self.assertRaises(ValueError):
                watch.draft_text(deal)
        self.assertIn("【下書きのみ】", watch.draft_text({
            "owner_handed_on": "2026-12-10", "owner_handed_ref": "decision-reference"}))

    def test_get_only_pagination(self):
        cfg = {"supabase_url_env": "TEST_URL", "supabase_key_env": "TEST_KEY", "page_size": 1}
        with patch.dict(watch.os.environ, {"TEST_URL": "https://example.invalid", "TEST_KEY": "example"}), \
             patch.object(watch, "urlopen") as urlopen:
            urlopen.side_effect = [contextlib.closing(io.StringIO(json.dumps([{"id": "a"}]))),
                                   contextlib.closing(io.StringIO("[]"))]
            self.assertEqual(watch.get_rows(cfg, "table", "id"), [{"id": "a"}])
            requests = [c.args[0] for c in urlopen.call_args_list]
            self.assertTrue(all(r.get_method() == "GET" for r in requests))
            self.assertIn("offset=1", requests[1].full_url)

    def test_dry_run_does_not_write_or_post(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = json.loads(watch.CONFIG.read_text())
            cfg["runtime_dir"] = str(Path(td) / "absent")
            args = SimpleNamespace(draft_deal_id=None, summary=False, dry_run=True,
                                   notify=True, write_draft=False)
            with patch.object(watch, "get_rows", return_value=[row()]), \
                 patch.object(watch, "urlopen") as post, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(watch.run(args, cfg), 0)
                post.assert_not_called()
            self.assertFalse(Path(cfg["runtime_dir"]).exists())

    def test_notification_failure_keeps_pending(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = json.loads(watch.CONFIG.read_text())
            cfg["runtime_dir"] = td
            args = SimpleNamespace(draft_deal_id=None, summary=False, dry_run=False,
                                   notify=True, write_draft=False)
            with patch.object(watch, "get_rows", return_value=[row()]), \
                 patch.dict(watch.os.environ, {cfg["slack_webhook_env"]: "https://example.invalid"}), \
                 patch.object(watch, "urlopen", side_effect=TimeoutError) as post:
                with self.assertRaises(TimeoutError):
                    watch.run(args, cfg)
                self.assertTrue(json.loads((Path(td) / "state.json").read_text())["pending"])
                with self.assertRaises(RuntimeError):
                    watch.run(args, cfg)
                self.assertEqual(post.call_count, 1)

    def test_pending_survives_healthy_run(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = json.loads(watch.CONFIG.read_text())
            cfg["runtime_dir"] = td
            state = Path(td) / "state.json"
            state.write_text(json.dumps({"pending": True}))
            args = SimpleNamespace(draft_deal_id=None, summary=False, dry_run=False,
                                   notify=True, write_draft=False)
            with patch.object(watch, "get_rows", return_value=[]):
                with self.assertRaises(RuntimeError):
                    watch.run(args, cfg)
            self.assertTrue(json.loads(state.read_text())["pending"])


if __name__ == "__main__":
    unittest.main()

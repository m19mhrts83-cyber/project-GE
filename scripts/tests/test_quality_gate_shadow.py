"""Record-only quality checks using synthetic input and a temporary state directory."""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_todoist_318_work as work
import jarvis_vendor_reply_slack_post as cards
from lib import quality_gate as gate


class ShadowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, JARVIS_QUALITY_GATE_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def records(self, employee):
        log, = (self.root / employee).glob("*.jsonl")
        return [json.loads(line)[0] for line in log.read_text().splitlines()]

    @patch.object(cards, "vr_sig", return_value="fixture")
    def test_cards_and_retry_preserve_payload(self, _signature):
        for mode in (False, True):
            for draft in ("example draft", "　 "):
                row = {"id": "private-id", "draft_text": draft}
                expected = cards.build_payload(row, url_mode=mode)
                for _ in range(2):
                    self.assertEqual(cards.build_payload(row, url_mode=mode, record_gate=True), expected)
        self.assertEqual(self.records("516"), [
            {"rule_id": "vendor_send_draft", "status": status, "count": count}
            for _ in range(2) for status, count in (("OK", 1), ("NG", 0)) for _ in range(2)
        ])

    @patch.object(cards, "vr_sig", return_value="fixture")
    def test_empty_draft_removes_send_button_only(self, _signature):
        def labels(payload):
            return [b["text"]["text"] for blk in payload["blocks"] if blk["type"] == "actions" for b in blk["elements"]]

        for mode in (False, True):
            empty = cards.build_payload({"id": "private-id", "draft_text": "　 "}, url_mode=mode, record_gate=True)
            self.assertEqual(labels(empty), ["編集して送信", "返信なし"])
            self.assertIn("品質ゲート NG", json.dumps(empty["blocks"], ensure_ascii=False))
            self.assertNotIn("送信確認", empty["text"])
            full = cards.build_payload({"id": "private-id", "draft_text": "example draft"}, url_mode=mode, record_gate=True)
            self.assertEqual(labels(full), ["この草案で送信", "編集して送信", "返信なし"])
            self.assertNotIn("品質ゲート NG", json.dumps(full["blocks"], ensure_ascii=False))

    @patch.object(cards, "vr_sig", return_value="fixture")
    def test_only_send_button_removed_when_order_changes(self, _signature):
        def labels(payload):
            return [b["text"]["text"] for blk in payload["blocks"] if blk["type"] == "actions" for b in blk["elements"]]

        original = cards._button_elements
        for mode in (False, True):
            for order in (lambda e: e[::-1], lambda e: [e[1], e[0], e[2]]):
                with patch.object(cards, "_button_elements",
                                  side_effect=lambda tid, *, url_mode, o=order: o(original(tid, url_mode=url_mode))):
                    empty = cards.build_payload({"id": "private-id", "draft_text": ""}, url_mode=mode)
                    full = cards.build_payload({"id": "private-id", "draft_text": "example draft"}, url_mode=mode)
                self.assertEqual(sorted(labels(empty)), ["編集して送信", "返信なし"])
                self.assertEqual(len(labels(full)), 3)

    def test_unavailable_gate_does_not_block(self):
        with patch.object(gate, "_config", side_effect=RuntimeError):
            result = gate.evaluate("516", "vendor_reply_send_card", "test", {"send_action": True, "has_draft": False})
        self.assertEqual(result.status, "要確認")
        self.assertFalse(gate.blocks_action(result))

    def test_artifacts_read_back_at_comment_time(self):
        folder = self.root / "saved"
        folder.mkdir()
        artifact = folder / "example.md"
        row = {"task_id": "private-id", "saved_dir": "saved", "artifact_names": [artifact.name]}
        required = {"labels": ["成果物必須"]}
        for content in ("example body", "　 "):
            artifact.write_text(content)
            work.observe_done_comment(row, required, self.root)
        artifact.unlink()
        for request in (required, {"description": "成果物不要"}, {}, {"labels": ["成果物必須", "成果物不要"]}):
            work.observe_done_comment(row, request, self.root)
        self.assertEqual([(r["status"], r["count"]) for r in self.records("318")],
                         [("OK", 1), ("NG", 0), ("NG", 0), ("OK", 0), ("要確認", 0), ("要確認", 0)])

    def test_result_metadata_and_precedence(self):
        result = gate.evaluate("516", "vendor_reply_send_card", "test", {"send_action": True, "has_draft": False})
        self.assertEqual((result.employee, result.outlet, result.version, result.target_id,
                          result.findings[0].reason_code), ("516", "vendor_reply_send_card", "1", "test", "draft_empty"))
        findings = []
        for state, code in (("OK", 0), ("要確認", 11), ("NG", 10)):
            findings.insert(0, gate.Finding("example", state, "example_reason", 0))
            mixed = gate.Result("318", "example", "1", "test", tuple(findings))
            self.assertEqual((mixed.status, mixed.exit_code), (state, code))

    def test_off_and_unregistered_check(self):
        policy = {"employee": "516", "mode": "off", "rules": [{"id": "test", "check": "unknown", "args": {}}]}
        with patch.object(gate, "_config", return_value={"version": "1", "outlets": {"test": policy}}):
            self.assertIsNone(gate.observe("516", "test", "private-id", {}))
            self.assertFalse(list(self.root.iterdir()))
            policy["mode"] = "observe"
            self.assertEqual(gate.observe("516", "test", "private-id", {}).exit_code, 11)

    def test_log_failure_does_not_block(self):
        bad_dir = self.root / "file"
        bad_dir.touch()
        with patch.dict(os.environ, JARVIS_QUALITY_GATE_DIR=str(bad_dir)):
            result = gate.observe("516", "vendor_reply_send_card", "test", {"send_action": True, "has_draft": False})
            self.assertEqual(result.status, "NG")

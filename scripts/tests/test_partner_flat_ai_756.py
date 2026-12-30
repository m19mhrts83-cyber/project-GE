"""Partner jobs preserve adopted rules in the prepared Cloud input."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_flat_ai_worker as worker


class Store:
    def __init__(self):
        self.writes = []
    def table(self, _):
        return self
    def update(self, value):
        self.writes.append(value)
        return self
    def eq(self, *_):
        return self
    def execute(self):
        return self


class PartnerFlatAI(unittest.TestCase):
    def test_prepared_input_contains_only_confirmed_matching_rule_output(self):
        store = Store()
        result = SimpleNamespace(text="candidate", provider="test", notes=[], label="test")
        with patch("jarvis_learned_rules.load_rulebook", return_value=SimpleNamespace(unavailable=False)), patch("jarvis_learned_rules.rewrite_lines", return_value=[("R211-1", "approved wording")]), patch.object(worker.flat, "generate", return_value=result) as generate:
            worker.run_job(store, {"id": "fixture", "purpose": "partner_draft:fixture", "prompt": '{"text":"full source"}'})
        self.assertIn("approved wording", generate.call_args.args[0])
        self.assertIn("full source", store.writes[-1]["notes"][0]["partnerPrompt"])
        self.assertEqual(store.writes[-1]["status"], "done")

    def test_unavailable_rulebook_never_generates(self):
        store = Store()
        with patch("jarvis_learned_rules.load_rulebook", return_value=SimpleNamespace(unavailable=True)), patch.object(worker.flat, "generate") as generate:
            worker.run_job(store, {"id": "fixture", "purpose": "partner_draft:fixture", "prompt": '{"text":"full source"}'})
        generate.assert_not_called()
        self.assertEqual(store.writes[-1]["status"], "error")

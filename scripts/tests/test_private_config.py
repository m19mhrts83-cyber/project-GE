"""非公開の設定 YAML の読み込み（scripts/jarvis_private_config.py）。値はすべて架空。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_private_config as pc  # noqa: E402

try:
    import yaml  # noqa: F401
except ImportError:
    yaml = None

REL = "config/sample.yaml"


class PrivateConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.private = Path(tmp.name) / "private"
        env = mock.patch.dict(os.environ, {"PRIVATE_DATA_REPO_DIR": str(self.private)})
        env.start()
        self.addCleanup(env.stop)

    def write(self, base: Path, text: str) -> None:
        path = base / REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_missing_stops_even_if_example_exists(self):
        path = self.repo / "config/sample.example.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("units: [{room: a}]\n", encoding="utf-8")
        with self.assertRaises(pc.PrivateConfigError):
            pc.resolve(REL, self.repo)

    def test_checkout_wins_over_private_clone(self):
        self.write(self.private, "units: []\n")
        self.assertEqual(pc.resolve(REL, self.repo), self.private / REL)
        self.write(self.repo, "units: []\n")
        self.assertEqual(pc.resolve(REL, self.repo), self.repo / REL)

    @unittest.skipIf(yaml is None, "PyYAML なし")
    def test_empty_or_broken_stops_without_echoing_content(self):
        for text in ("", "units: []\n", "other: 1\n", "units: [secret-value\n"):
            self.write(self.repo, text)
            with self.assertRaises(pc.PrivateConfigError) as ctx:
                pc.load_units_yaml(REL, self.repo)
            self.assertNotIn("secret-value", str(ctx.exception))

    def test_owner_mobile_stops_when_missing_or_empty(self):
        with self.assertRaises(pc.PrivateConfigError):
            pc.owner_mobile(self.repo)
        path = self.repo / pc.OWNER_CONTACT_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        for text in ('{}', '{"mobile": ""}', 'not json'):
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(pc.PrivateConfigError):
                pc.owner_mobile(self.repo)
        path.write_text('{"mobile": "090-0000-0000"}', encoding="utf-8")
        self.assertEqual(pc.owner_mobile(self.repo), "090-0000-0000")

    @unittest.skipIf(yaml is None, "PyYAML なし")
    def test_transfer_amounts_stops_unless_both_are_valid(self):
        with self.assertRaises(pc.PrivateConfigError):
            pc.transfer_amounts("sample", self.repo)
        path = self.repo / pc.TRANSFER_AMOUNTS_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        for body in (
            "{}",
            "sample: {amount_jpy: 1}",
            "sample: {amount_jpy: 0, keep_floor_jpy: 1}",
            "sample: {amount_jpy: '1', keep_floor_jpy: 1}",
            "sample: {amount_jpy: true, keep_floor_jpy: 1}",
            "sample: {amount_jpy: 1, keep_floor_jpy: -1}",
        ):
            path.write_text(f"rails:\n  {body}\n", encoding="utf-8")
            with self.assertRaises(pc.PrivateConfigError):
                pc.transfer_amounts("sample", self.repo)
        path.write_text("rails:\n  sample: {amount_jpy: 2, keep_floor_jpy: 0}\n", encoding="utf-8")
        self.assertEqual(pc.transfer_amounts("sample", self.repo), {"amount_jpy": 2, "keep_floor_jpy": 0})

    @unittest.skipIf(yaml is None, "PyYAML なし")
    def test_reads_units(self):
        self.write(self.private, "units:\n  - room: a\n")
        self.assertEqual(pc.load_units_yaml(REL, self.repo)["units"], [{"room": "a"}])


if __name__ == "__main__":
    unittest.main()

"""個人設定の優先順位・非公開 env への退避と YAML 展開（通信なし）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_personal_config as pc
import jarvis_schedule_watch as sw


class PersonalConfigTest(unittest.TestCase):
    def test_environment_wins_without_reading_file(self):
        with patch.dict(os.environ, {"OWNER_TEST_EMAIL": "owner@example.invalid"}), \
             patch.object(Path, "read_text", side_effect=AssertionError("must not read")):
            self.assertEqual(pc.personal_value("OWNER_TEST_EMAIL"), "owner@example.invalid")

    def test_empty_environment_uses_private_file_without_evaluation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.env"
            p.write_text("export OWNER_TEST_EMAIL='private@example.invalid' # comment\n"
                         "OWNER_TEST_TEXT='$(never-execute)'\n")
            with patch.dict(os.environ, {"OWNER_TEST_EMAIL": "", "JARVIS_ENV_FILE": str(p)}, clear=True):
                self.assertEqual(pc.personal_value("OWNER_TEST_EMAIL"), "private@example.invalid")
                self.assertEqual(pc.personal_value("OWNER_TEST_TEXT"), "$(never-execute)")

    def test_missing_files_return_empty(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "read_text", side_effect=OSError):
            self.assertEqual(pc.personal_value("OWNER_TEST_EMAIL"), "")

    def test_schedule_expands_keys_after_yaml_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "watch.yaml"
            p.write_text('collect:\n  launchd_prefix: "${OWNER_TEST_PREFIX}"\n'
                         'overrides:\n  "launchd:${OWNER_TEST_PREFIX}weekly": {zero_ok: true}\n')
            with patch.object(sw, "personal_value", return_value='demo: # '):
                cfg = sw.load_config(p)
            self.assertEqual(cfg["collect"]["launchd_prefix"], 'demo: # ')
            self.assertTrue(cfg["overrides"]['launchd:demo: # weekly']["zero_ok"])
            with patch.object(sw, "personal_value", return_value=""):
                with self.assertRaisesRegex(ValueError, "OWNER_TEST_PREFIX"):
                    sw.load_config(p)


if __name__ == "__main__":
    unittest.main()

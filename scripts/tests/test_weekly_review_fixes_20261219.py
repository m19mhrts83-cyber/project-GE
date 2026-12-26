"""314 週次レビュー 2026-12-19 の修正の確認。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_weekly_review_314 as wr  # noqa: E402


class HardImportTest(unittest.TestCase):
    def test_top_level_import_counts(self):
        self.assertTrue(wr._hard_import("import yaml\n", "yaml"))
        self.assertTrue(wr._hard_import("from yaml import safe_load\n", "yaml"))

    def test_lazy_import_without_try_counts(self):
        # 関数の中でも try で守っていなければ要る（落ちる）
        self.assertTrue(wr._hard_import("def f():\n    import requests\n    return requests.get\n", "requests"))

    def test_import_right_after_try_is_optional(self):
        src = "def load():\n    try:\n        import yaml  # type: ignore\n\n        return yaml\n    except Exception:\n        return []\n"
        self.assertFalse(wr._hard_import(src, "yaml"))

    def test_other_module_with_same_prefix_is_ignored(self):
        self.assertFalse(wr._hard_import("import yamlfix\nimport requests_oauthlib\n", "yaml"))
        self.assertFalse(wr._hard_import("import requests_oauthlib\n", "requests"))


class VendorDailyRunnerTest(unittest.TestCase):
    def test_runner_waits_for_network_before_run(self):
        p = Path(__file__).resolve().parents[2] / "launchd" / "vendor_outreach_daily_report_runner.sh"
        s = p.read_text(encoding="utf-8").split("set -euo pipefail", 1)[1]  # 先頭コメントの使い方は除く
        self.assertIn("wait_network()", s)
        self.assertLess(s.index("wait_network ||"), s.index('"${CMD[@]}"'))


if __name__ == "__main__":
    unittest.main()

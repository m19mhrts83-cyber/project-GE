import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fb_pr_guard as fb


class FbGuardTest(unittest.TestCase):
    def test_sensitive_text_is_flagged_without_echo(self):
        patterns = json.loads(fb.POLICY.read_text())["sensitive_patterns"]
        for sample in ("９号室", "３丁目", "２万円", "物件名：テスト", "住所: サンプル"):
            with self.subTest(sample=sample):
                hits = list(fb.findings([(1, sample)], patterns, set()))
                self.assertTrue(hits)
                self.assertNotIn(sample, str(hits))
        self.assertFalse(list(fb.findings([(1, "物件名：[伏字] / 住所: （非公開）")], patterns, set())))

    def test_cli_checks_staged_content_and_body(self):
        with tempfile.TemporaryDirectory() as root:
            body = Path(root) / "body"
            with patch.object(sys, "argv", ["guard", "--body-file", str(body)]):
                for content, staged, code in [
                    ("本文", [], 1),
                    ("マージ区分: 軽い直し", [], 0),
                    ("マージ区分: 要判断\n２号室", [], 1),
                    ("マージ区分: 記録のみ", [(1, "３号室")], 1),
                ]:
                    body.write_text(content, encoding="utf-8")
                    with self.subTest(content=content, staged=staged), patch.object(
                        fb.guard, "changed", return_value=(["record.md"], {"record.md": staged})
                    ):
                        self.assertEqual(fb.main(), code)

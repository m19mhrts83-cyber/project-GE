"""従量課金の AI API を呼ぶ所を戻さない（59_ 従量課金ゼロ・2026-12-13）。

神大家AIナビ（course_theme・埋め込み）と周辺MAP（SHUHEN_GEMINI_API_KEY）は対象外。
"""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
METERED = re.compile(r"generativelanguage\.googleapis|api\.anthropic\.com|api\.openai\.com|api\.x\.ai")
FILES = [
    "scripts/jarvis_night_triage.py",
    "scripts/jarvis_gha_gmail_triage.py",
    "scripts/jarvis_gha_partner_triage.py",
    "scripts/jarvis_dashboard_lanes.py",
    "scripts/jarvis_other_mail_digest.py",
]


class NoMeteredAiTest(unittest.TestCase):
    def test_no_metered_endpoint(self):
        for f in FILES:
            src = (REPO / f).read_text(encoding="utf-8")
            self.assertIsNone(METERED.search(src), f"{f} calls a metered AI API")
            self.assertNotIn('environ.get("GEMINI_API_KEY")', src, f"{f} reads GEMINI_API_KEY")

    def test_shuhen_uses_only_its_own_key(self):
        for f in ("scripts/shuhen_auto_pipeline.py", "scripts/shuhen_auto_server.py"):
            src = (REPO / f).read_text(encoding="utf-8")
            self.assertNotIn('"GEMINI_API_KEY")', src, f"{f} falls back to the shared GEMINI_API_KEY")

    def test_partner_judge_is_rule_only(self):
        import sys

        sys.path.insert(0, str(REPO / "scripts"))
        import jarvis_gha_partner_triage as m

        c = {"subject": "ご確認のお願い", "body": "お世話になっております。", "folder": "x"}
        self.assertEqual(m.maybe_gemini_judge(c, allow_gemini=True), m.heuristic_judge(c))


if __name__ == "__main__":
    unittest.main()

"""314 週次レビュー 2026-12-12 の修正のテスト（機械チェックの誤検知・依存の宣言）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_weekly_review_314 as w  # noqa: E402


class ErrorLineTest(unittest.TestCase):
    def test_lowercase_traceback_variable_is_not_error(self):
        # contextlib の行。数えると本当の原因（ConnectError）が上位3件から押し出される
        self.assertFalse(w.is_error_line("    self.gen.throw(typ, value, traceback)"))

    def test_traceback_header_and_real_error_still_count(self):
        self.assertTrue(w.is_error_line("Traceback (most recent call last):"))
        self.assertTrue(w.is_error_line("httpx.ConnectError: [Errno 8] nodename nor servname provided"))

    def test_fails_none_is_normal(self):
        self.assertFalse(w.is_error_line("📎 night_pipeline counts: line=0 export=0 fails=なし"))
        self.assertFalse(w.is_error_line("fails=0"))
        self.assertTrue(w.is_error_line("📎 night_pipeline counts: line=3 export=1 fails=2"))


class AiCallLineTest(unittest.TestCase):
    def test_false_positives_of_this_week(self):
        for ln in (
            '"anthropic_or_openai_key": re.compile(r"\\bsk-(?:ant-|proj-)?[A-Za-z0-9_\\-]{20,}"),',
            '"users.noreply.github.com", "noreply.github.com", "anthropic.com",',
            '"cursor": ("Mac で cursor-agent に再ログイン", "cursor-agent login"),',
            "#   AI … 実在するスクリプトに AI の呼び出し（anthropic／openai の import・claude -p など）がある",
            'r"^\\s*(?:import|from)\\s+(?:anthropic|openai|google\\.genai)\\b"',
            "// openai を使う時はここ",
        ):
            self.assertFalse(w.is_ai_call_line(ln), ln)

    def test_real_calls_still_flagged(self):
        for ln in (
            "import anthropic",
            "client = anthropic.Anthropic()",
            'url = "https://api.anthropic.com/v1/messages"',
            'const apiKey = (Deno.env.get("GEMINI_API_KEY") || "").trim();',
            'out = run("cursor-agent -p " + q)',
            "claude -p \"$PROMPT\"",
        ):
            self.assertTrue(w.is_ai_call_line(ln), ln)


class WorkflowDepsTest(unittest.TestCase):
    def test_todoist_cleanup_bulk_declares_pyyaml(self):
        # 318 の handoff 経由で PyYAML を遅延 import する関数がある。使う道に入っても落ちないよう入れておく
        missing = w.collect_workflow_deps()
        self.assertNotIn("todoist-cleanup-bulk.yml: pyyaml", missing)


if __name__ == "__main__":
    unittest.main()

"""周辺MAPの `claude -p` 起動行の試験（アイテム570・⑤ Claude Code 2.1.356 の回）。本物の claude は呼ばない。"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import shuhen_auto_pipeline as m  # noqa: E402


class ClaudeCmdTest(unittest.TestCase):
    def test_text_only_has_no_tools_and_no_mcp(self):
        c = m.claude_cmd("claude")
        self.assertEqual(c[:2], ["claude", "-p"])
        self.assertIn("--strict-mcp-config", c)
        i = c.index("--tools")
        self.assertEqual(c[i + 1], "")
        self.assertNotIn("--allowedTools", c)

    def test_web_search_is_offered_and_allowed(self):
        c = m.claude_cmd("claude", use_web_search=True)
        self.assertIn("--strict-mcp-config", c)
        self.assertEqual(c[c.index("--tools") + 1], "WebSearch")
        # 1つの値で渡す（複数の値に割ると起動を止める版がある）
        self.assertEqual(c[c.index("--allowedTools") + 1], "WebSearch")
        self.assertEqual(c.count("--allowedTools"), 1)

    def test_llm_text_sends_prompt_on_stdin_not_argv(self):
        # 末尾の --allowedTools にプロンプトが吸われないよう、プロンプトは標準入力で渡す
        done = subprocess.CompletedProcess(args=[], returncode=0, stdout="OK\n", stderr="")
        with mock.patch.object(m.shutil, "which", return_value="/x/claude"), \
                mock.patch.object(m.subprocess, "run", return_value=done) as run:
            self.assertEqual(m.llm_text("やあ", use_web_search=True), "OK")
        args, kwargs = run.call_args
        self.assertEqual(args[0], m.claude_cmd("/x/claude", use_web_search=True))
        self.assertEqual(kwargs["input"], "やあ")
        self.assertNotIn("やあ", args[0])


if __name__ == "__main__":
    unittest.main()

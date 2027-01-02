"""アイテム622: Notion MCP のラッパーが .env の他の鍵を子に渡さない／op 経由の #consult。"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import jarvis_slack_webhook_post as m  # noqa: E402


def _exe(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class NotionMcpWrapperTest(unittest.TestCase):
    def test_passes_only_notion_token(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            env_file = tmp / "private.env"
            env_file.write_text(
                'SLACK_WEBHOOK_AI_TEAM_CONSULT="dummy-consult"\nNOTION_API_TOKEN="dummy-notion"\nOTHER_SECRET=x\n',
                encoding="utf-8",
            )
            fake_npx = _exe(tmp / "npx", '#!/bin/sh\necho "ARGS:$*"\nenv\n')
            out = subprocess.run(
                ["bash", str(ROOT / "scripts" / "jarvis_notion_mcp.sh")],
                env={**os.environ, "JARVIS_PRIVATE_ENV": str(env_file), "JARVIS_NPX": str(fake_npx),
                     "SLACK_WEBHOOK_AI_TEAM_OPS": "from-parent"},
                capture_output=True, text=True, check=True,
            ).stdout
        self.assertIn("ARGS:-y @notionhq/notion-mcp-server", out)
        self.assertIn("NOTION_TOKEN=dummy-notion", out)
        self.assertNotIn("SLACK_WEBHOOK", out)
        self.assertNotIn("OTHER_SECRET", out)


@unittest.skipIf(shutil.which("zsh") is None, "zsh が無い環境")
class OpAgentRunTest(unittest.TestCase):
    def test_unsets_env_copy_and_hides_token(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            env_file = tmp / "private.env"
            env_file.write_text("SLACK_WEBHOOK_AI_TEAM_CONSULT=old-from-env\n", encoding="utf-8")
            refs = tmp / "refs.env"
            refs.write_text("SLACK_WEBHOOK_AI_TEAM_CONSULT=op://v/SLACK_WEBHOOK_AI_TEAM_CONSULT/password\n", encoding="utf-8")
            # 偽の op: run --env-file=… -- cmd… を受け、参照の代わりに固定値を入れて cmd を動かす
            fake_op = _exe(tmp / "op", '#!/bin/sh\n[ "$1" = run ] || exit 9\nshift 2\n[ "$1" = -- ] && shift\n'
                           '[ -n "$OP_SERVICE_ACCOUNT_TOKEN" ] || exit 8\n'
                           'SLACK_WEBHOOK_AI_TEAM_CONSULT=from-op exec "$@"\n')
            fake_sec = _exe(tmp / "security", "#!/bin/sh\necho dummy-sa\n")
            out = subprocess.run(
                ["zsh", str(ROOT / "scripts" / "jarvis_op_agent_run.sh"), str(refs), "/usr/bin/env"],
                env={**os.environ, "JARVIS_PRIVATE_ENV_FILE": str(env_file), "OP_BIN": str(fake_op),
                     "SECURITY_BIN": str(fake_sec)},
                capture_output=True, text=True, check=True,
            ).stdout
        self.assertIn("SLACK_WEBHOOK_AI_TEAM_CONSULT=from-op", out)
        self.assertNotIn("old-from-env", out)
        self.assertNotIn("OP_SERVICE_ACCOUNT_TOKEN", out)
        self.assertIn("JARVIS_OP_AGENT_RUN=1", out)


class ConsultReexecGuardTest(unittest.TestCase):
    def _run(self, env: dict[str, str], argv0: str) -> list:
        called: list = []
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(m.os, "execv", lambda *a: called.append(a)), \
                mock.patch.object(m.sys, "argv", [argv0, "--channel", "consult"]):
            for k in ("SLACK_WEBHOOK_AI_TEAM_CONSULT", "JARVIS_OP_AGENT_RUN", "JARVIS_SLACK_CONSULT_OP_DISABLE"):
                if k not in env:
                    os.environ.pop(k, None)
            m._reexec_under_op_for_consult()
        return called

    def test_skipped_when_env_present(self) -> None:
        self.assertEqual(self._run({"SLACK_WEBHOOK_AI_TEAM_CONSULT": "present"}, m.__file__), [])

    def test_skipped_inside_op_run(self) -> None:
        self.assertEqual(self._run({"JARVIS_OP_AGENT_RUN": "1"}, m.__file__), [])

    def test_skipped_when_not_started_directly(self) -> None:
        self.assertEqual(self._run({}, "/some/test/runner"), [])


if __name__ == "__main__":
    unittest.main()

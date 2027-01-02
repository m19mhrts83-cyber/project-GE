"""アイテム622: Notion MCP のラッパーが .env の他の鍵を子に渡さない／op 経由の #consult。"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _exe(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_notion_mcp_passes_only_notion_token(tmp_path: Path) -> None:
    env_file = tmp_path / "private.env"
    env_file.write_text(
        'SLACK_WEBHOOK_AI_TEAM_CONSULT="dummy-consult"\nNOTION_API_TOKEN="dummy-notion"\nOTHER_SECRET=x\n',
        encoding="utf-8",
    )
    fake_npx = _exe(tmp_path / "npx", "#!/bin/sh\necho \"ARGS:$*\"\nenv\n")
    out = subprocess.run(
        ["bash", str(ROOT / "scripts" / "jarvis_notion_mcp.sh")],
        env={**os.environ, "JARVIS_PRIVATE_ENV": str(env_file), "JARVIS_NPX": str(fake_npx),
             "SLACK_WEBHOOK_AI_TEAM_OPS": "from-parent"},
        capture_output=True, text=True, check=True,
    ).stdout
    assert "ARGS:-y @notionhq/notion-mcp-server" in out
    assert "NOTION_TOKEN=dummy-notion" in out
    assert "SLACK_WEBHOOK" not in out
    assert "OTHER_SECRET" not in out


@pytest.mark.skipif(shutil.which("zsh") is None, reason="zsh が無い環境")
def test_op_agent_run_unsets_env_copy_and_hides_token(tmp_path: Path) -> None:
    env_file = tmp_path / "private.env"
    env_file.write_text("SLACK_WEBHOOK_AI_TEAM_CONSULT=old-from-env\n", encoding="utf-8")
    refs = tmp_path / "refs.env"
    refs.write_text("SLACK_WEBHOOK_AI_TEAM_CONSULT=op://v/SLACK_WEBHOOK_AI_TEAM_CONSULT/password\n", encoding="utf-8")
    # 偽の op: run --env-file=… -- cmd… を受け、参照の代わりに固定値を入れて cmd を動かす
    fake_op = _exe(tmp_path / "op", '#!/bin/sh\n[ "$1" = run ] || exit 9\nshift 2\n'
                   '[ -n "$OP_SERVICE_ACCOUNT_TOKEN" ] || exit 8\n'
                   'SLACK_WEBHOOK_AI_TEAM_CONSULT=from-op exec "$@"\n')
    fake_sec = _exe(tmp_path / "security", "#!/bin/sh\necho dummy-sa\n")
    out = subprocess.run(
        ["zsh", str(ROOT / "scripts" / "jarvis_op_agent_run.sh"), str(refs), "/usr/bin/env"],
        env={**os.environ, "JARVIS_PRIVATE_ENV_FILE": str(env_file), "OP_BIN": str(fake_op),
             "SECURITY_BIN": str(fake_sec)},
        capture_output=True, text=True, check=True,
    ).stdout
    assert "SLACK_WEBHOOK_AI_TEAM_CONSULT=from-op" in out
    assert "old-from-env" not in out
    assert "OP_SERVICE_ACCOUNT_TOKEN" not in out
    assert "JARVIS_OP_AGENT_RUN=1" in out


def test_consult_reexec_skipped_when_env_present(monkeypatch) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import jarvis_slack_webhook_post as m

    called = []
    monkeypatch.setattr(m.os, "execv", lambda *a: called.append(a))
    monkeypatch.setenv("SLACK_WEBHOOK_AI_TEAM_CONSULT", "present")
    m._reexec_under_op_for_consult()
    monkeypatch.delenv("SLACK_WEBHOOK_AI_TEAM_CONSULT")
    monkeypatch.setenv("JARVIS_OP_AGENT_RUN", "1")
    m._reexec_under_op_for_consult()
    assert called == []


def test_consult_reexec_skipped_under_pytest(monkeypatch) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import jarvis_slack_webhook_post as m

    called = []
    monkeypatch.setattr(m.os, "execv", lambda *a: called.append(a))
    monkeypatch.delenv("SLACK_WEBHOOK_AI_TEAM_CONSULT", raising=False)
    monkeypatch.delenv("JARVIS_OP_AGENT_RUN", raising=False)
    m._reexec_under_op_for_consult()
    assert called == []

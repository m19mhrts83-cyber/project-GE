# -*- coding: utf-8 -*-
"""MyAXA の ID・パスワードを 1Password「エージェント」保管庫から読む（アイテム753）。

- 読む鍵: 読み取り専用サービスアカウント jarvis-agents（キーチェーン `-s op-sa-jarvis-agents`）。
  トークンは op の子プロセスの環境変数にだけ渡し、argv・ログには出さない。
- 場所: op://<保管庫ID>/myweb.axa.co.jp/<username|password>（保管庫名は失敗することがあるので ID で書く）。
- 読めなかった回は VaultReadFailed（理由は `vault_read_failed` だけ）で止める。
  `.env` の AXA_MYAXA_* へはフォールバックしない。
- 値・トークンはどこにも出さない（例外メッセージにも入れない）。
"""
from __future__ import annotations

import os
import subprocess
from typing import Callable

VAULT_ID = "umwcjvehjykpr3ibzwk5a6ueuq"
ITEM_TITLE = "myweb.axa.co.jp"
TOKEN_SERVICE = "op-sa-jarvis-agents"
REASON = "vault_read_failed"

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class VaultReadFailed(RuntimeError):
    """保管庫から MyAXA の認証を読めなかった。メッセージは理由コードだけ。"""

    def __init__(self) -> None:
        super().__init__(REASON)


def _ref(field: str) -> str:
    return f"op://{VAULT_ID}/{ITEM_TITLE}/{field}"


def _read_token(runner: Runner) -> str:
    # 62_ の書き方どおりサービス名だけで引く
    proc = runner(
        ["/usr/bin/security", "find-generic-password", "-s", TOKEN_SERVICE, "-w"],
        capture_output=True,
        text=True,
    )
    tok = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    if not tok:
        raise VaultReadFailed()
    return tok


def read_axa_credentials(
    *, runner: Runner | None = None, op_bin: str | None = None
) -> tuple[str, str]:
    """(ID, パスワード) を返す。読めない・空なら VaultReadFailed。"""
    run = runner or subprocess.run
    op = op_bin or os.environ.get("OP_BIN", "").strip() or "/usr/local/bin/op"
    try:
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "TMPDIR")}
        env["OP_SERVICE_ACCOUNT_TOKEN"] = _read_token(run)
        values: list[str] = []
        for field in ("username", "password"):
            proc = run([op, "read", "--no-newline", _ref(field)], capture_output=True, text=True, env=env)
            val = (proc.stdout or "").strip() if proc.returncode == 0 else ""
            if not val:
                raise VaultReadFailed()
            values.append(val)
    except VaultReadFailed:
        raise
    except Exception:
        # op が無い・起動失敗など。原因の文面に値が混ざらないよう理由コードに畳む
        raise VaultReadFailed() from None
    return values[0], values[1]

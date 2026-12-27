#!/usr/bin/env python3
"""Zaim（財務）の「SBI 証券」口座の評価額を1件読む（インデックス枠の正本）。

何をする物か
------------
SBI サイトへの直ログインは壊れやすいので、週次はこちらを正とする。
中身は scripts/jarvis_zaim_mhi_balance.py（Zaim の口座残高を読む本体）に、口座名とラベルを渡して呼ぶだけ。
Zaim の記録・口座は書き換えない。ファンドの内訳は scripts/jarvis_securities_holdings.py。

使い方
------
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  PY=~/selenium_env/venv/bin/python   # playwright の入った Python。本体も同じ Python で動く
  $PY scripts/jarvis_zaim_sbi_balance.py --json            # 評価額を JSON 1行で（付けなくても同じ）
  $PY scripts/jarvis_zaim_sbi_balance.py --list            # 読めた口座名と残高を並べる（口座名の突合用）
  $PY scripts/jarvis_zaim_sbi_balance.py --match "証券X"   # 口座名をその場で変える
  $PY scripts/jarvis_zaim_sbi_balance.py --dry-run         # ログインせず、本体へ渡すコマンドだけ表示

呼び出し元: scripts/jarvis_portfolio_weekly.py（--json）。

出力:
- 標準出力に {"status": "ok", "value_jpy": …, "account": …, "note": …, "source": "zaim"}。
  残高が入るので、公開の場所へ貼らない。
- 終了コード: 0=読めた・--dry-run／1=ログインや画面の読取に失敗／2=口座が見つからない・引数の誤り

設定（環境変数。見本は config/jarvis_zaim_sbi_balance.example.env）
-------------------------------------------------------------------
- ZAIM_SBI_ACCOUNT_MATCH  Zaim の口座名に含まれる語（任意・カンマ区切り。既定 "SBI 証券,SBI証券"）。--match が優先
- ZAIM_SBI_LABEL          見つからない時の文に出す呼び名（任意。既定 SBI証券）
- Zaim のログインと、ログイン済み状態の置き場は本体側（zaim_budget_sync）の設定をそのまま使う。
  このスクリプトは秘密の値を読まない。

画面（headless）:
- 既定で画面なし（本体が Playwright の headless で動く。Selenium は使わない）。
  --headed は、ログインの様子を目で見たい時だけ。

テスト: python -m unittest scripts/tests/test_jarvis_zaim_sbi_balance.py（ネット・画面・ログインなし）
"""
from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BALANCE_SCRIPT = REPO / "scripts" / "jarvis_zaim_mhi_balance.py"
DEFAULT_MATCH = "SBI 証券,SBI証券"
DEFAULT_LABEL = "SBI証券"


def setting(override: str, key: str, default: str) -> str:
    """引数 → 環境変数 → 既定。空白だけの値は未設定とみなす。"""
    return override.strip() or (os.environ.get(key) or "").strip() or default


def build_command(args: argparse.Namespace) -> list[str]:
    cmd = [sys.executable, str(BALANCE_SCRIPT)]
    # 本体は --json があると一覧を出さないので、--list だけの時は付けない
    if args.json or not args.list:
        cmd.append("--json")
    cmd += [
        "--match",
        setting(args.match, "ZAIM_SBI_ACCOUNT_MATCH", DEFAULT_MATCH),
        "--label",
        setting("", "ZAIM_SBI_LABEL", DEFAULT_LABEL),
    ]
    if args.headed:
        cmd.append("--headed")
    if args.list:
        cmd.append("--list")
    return cmd


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Zaim の「SBI 証券」口座の評価額を読む（読むだけ）")
    ap.add_argument("--json", action="store_true", help="JSON 1行で出す（既定。--list と併せると一覧は出ない）")
    ap.add_argument("--list", action="store_true", help="読めた口座名と残高を並べる（突合用）")
    ap.add_argument("--headed", action="store_true", help="ブラウザの画面を出す（既定は画面なし）")
    ap.add_argument("--match", default="", help="口座名に含まれる語（カンマ区切り。ZAIM_SBI_ACCOUNT_MATCH より優先）")
    ap.add_argument("--dry-run", action="store_true", help="ログインせず、本体へ渡すコマンドだけ表示")
    args = ap.parse_args(argv)
    cmd = build_command(args)
    if args.dry_run:
        print(shlex.join(cmd))
        return 0
    return subprocess.call(cmd, cwd=str(REPO))


if __name__ == "__main__":
    raise SystemExit(main())

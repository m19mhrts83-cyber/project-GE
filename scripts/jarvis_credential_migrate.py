#!/usr/bin/env python3
"""暫定の置き場（Mac キーチェーンの旧項目）にあるパスワードを、保存の関数の「今」へ移す（一度きり）。

アイテム321 P1。例：野村持株会（アイテム320 で変えたパスワードの暫定置き場 → エージェント保管庫）。

  # 計画だけ表示（既定。何も書かない・値は読まない）
  python scripts/jarvis_credential_migrate.py --site nomura_mochikabu --field password \
      --legacy-service nomura-mochikabu-pw --legacy-account nomura-mochikabu --to 1password
  # 実行（移し先の「今」が空の時だけ書く。読み戻して一致を確かめ、Slack で一報）
  python scripts/jarvis_credential_migrate.py ... --apply

決まり（65_ 12/6）：①消さない（移し元は残す。移し先に違う値が既にあれば上書きせず止める）
②変えたら Slack で一報（項目と時刻だけ）③値はログ・画面・Slack に出さない。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_credential_store as store  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402


def read_legacy_keychain(service: str, account: str, runner: Callable[..., Any] = subprocess.run) -> str | None:
    """旧キーチェーン項目を読む（メモリ内だけ）。無ければ None。"""
    proc = runner(
        ["security", "find-generic-password", "-a", account, "-s", service, "-w"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    return (proc.stdout or "").rstrip("\n") or None


def plan_or_apply(
    *,
    site: str,
    field: str,
    legacy_service: str,
    legacy_account: str,
    to: str,
    apply: bool,
    backend: store.Backend | None = None,
    legacy_reader: Callable[[str, str], str | None] | None = None,
) -> dict[str, Any]:
    """結果は値を含まない dict。status: planned / imported / same / conflict / legacy_missing"""
    reader = legacy_reader or read_legacy_keychain
    be = backend or store._BACKENDS[to]()
    run_id = audit.new_run_id("credmigrate")
    out: dict[str, Any] = {"site": site, "field": field, "to": be.name, "run_id": run_id, "apply": apply}
    if not apply:
        # 計画だけ：旧項目の有無と、移し先の「今」の有無だけ（値は見ない）
        out["status"] = "planned"
        out["dest_has_current"] = store.exists(site, field, backend=be)
        return out
    value = reader(legacy_service, legacy_account)
    if value is None:
        out["status"] = "legacy_missing"
        return out
    store.use_slack_notice()
    out["status"] = store.import_current(site, field, value, run_id=run_id, backend=be)
    del value
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", required=True)
    ap.add_argument("--field", default="password")
    ap.add_argument("--legacy-service", required=True)
    ap.add_argument("--legacy-account", required=True)
    ap.add_argument("--to", default=os.environ.get("JARVIS_CRED_BACKEND", "1password"), choices=["1password", "keychain"])
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    try:
        res = plan_or_apply(
            site=args.site,
            field=args.field,
            legacy_service=args.legacy_service,
            legacy_account=args.legacy_account,
            to=args.to,
            apply=args.apply,
        )
    except store.CredentialStoreError as e:
        print(json.dumps({"ok": False, "reason": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": res["status"] in ("planned", "imported", "same"), **res}, ensure_ascii=False))
    return 0 if res["status"] in ("planned", "imported", "same") else 1


if __name__ == "__main__":
    raise SystemExit(main())

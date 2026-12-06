#!/usr/bin/env python3
"""社員ページのプロンプトの「原文の型」を Supabase に置く（2026-12-06）。AI は呼ばない。

いけともさん（池田朋弘さん）のハンズオンで受講者に配られたプロンプトの型は、公開リポに入れない。
元のファイルは非公開の config/iketomo_prompt_templates.private.json（非公開リポ project-GE-private に写す）。
このスクリプトはそれを読み、Supabase の agent_prompt_templates（service_role だけが読める表）へ upsert する。
ダッシュボードはログイン後にサーバー側でこの表を読み、社員の値を差し込む（読めない時は自作の文に戻る）。

使い方:
  python scripts/agent_prompt_template_seed.py --check   # 型の形だけ確かめる（書かない）
  python scripts/agent_prompt_template_seed.py           # Supabase へ置く
（JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY は環境変数か .env.jarvis_private。値は表示しない）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_private_config import PrivateConfigError, resolve  # noqa: E402

TEMPLATE_REL = "config/iketomo_prompt_templates.private.json"
TABLE = "agent_prompt_templates"
# 画面（apps/jarvis-dashboard/lib/iketomoPrompt.ts）が使う欄。足りなければ置かない
REQUIRED = ("key", "version", "head", "flow_header", "trigger", "node", "report", "separator", "actor_labels", "tail")


def load_template(path: Path | None = None) -> dict[str, Any]:
    p = path or resolve(TEMPLATE_REL)
    data = json.loads(p.read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED if not data.get(k)]
    if missing:
        raise SystemExit(f"型に足りない欄があります: {', '.join(missing)}")
    for k in ("trigger", "node", "report"):
        if "{{" not in data[k]:
            raise SystemExit(f"{k} に差し込み口（{{{{…}}}}）がありません")
    return data


def load_env() -> None:
    need = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if all(os.environ.get(k) for k in need):
        return
    for env in (REPO / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private"):
        if not env.exists():
            continue
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip().removeprefix("export ")
            k, sep, v = line.partition("=")
            if sep and k.strip() in need and not os.environ.get(k.strip()):
                os.environ[k.strip()] = v.strip().strip('"').strip("'")
        return


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="型の形だけ確かめる（Supabase へは書かない）")
    ap.add_argument("--file", type=Path, help=f"型のファイル（既定 {TEMPLATE_REL}）")
    args = ap.parse_args()
    try:
        tpl = load_template(args.file)
    except PrivateConfigError as e:
        print(e, file=sys.stderr)
        return 2
    print(f"型: {tpl['key']} 版 {tpl['version']}（{len(json.dumps(tpl, ensure_ascii=False))} 字）")
    if args.check:
        return 0
    load_env()
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return 2
    from supabase import create_client

    body = {k: v for k, v in tpl.items() if k not in ("key", "version", "source")}
    row = {
        "key": tpl["key"],
        "version": tpl["version"],
        "source": tpl.get("source", ""),
        "body": body,
        "active": True,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    create_client(url, key).table(TABLE).upsert(row, on_conflict="key").execute()
    print(f"Supabase {TABLE} に置きました: {tpl['key']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

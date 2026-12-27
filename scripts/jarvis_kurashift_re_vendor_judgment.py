#!/usr/bin/env python3
"""地場業者の返信への判断を、業者台帳の notes に1行追記する。

何をする物か
------------
Dashboard の「業者返信」の判断ボタン（applyVendorReplyJudgment）が kurashift_jobs に積む
job_type=re_vendor_judgment の中身。status・返信日は変えず、notes の末尾に「 | 」区切りで足す。
その後 jarvis_kurashift_vendor_sync.py --apply を呼ぶ（台帳が Supabase 正本の時、sync は何もせず正常終了する）。
**--dry-run を付けないと台帳を書き換える。同じ --note で2回動かすと2行付く。** 業者への送信はしない。

使い方
------
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  PY=${KURASHIFT_PYTHON:-python3}   # PyYAML・supabase の入った Python
  $PY scripts/jarvis_kurashift_re_vendor_judgment.py \\
    --vendor-id example-001 --note "2026-01-01 返信判断: 担当待ち" --dry-run   # 書かずに結果だけ表示
  （--dry-run を外すと追記する）

呼び出し元: scripts/jarvis_kurashift_job_worker.py（--vendor-id・--note と、あれば --judgment）。

入力:
- --vendor-id  業者台帳の id（必須）
- --note       追記する文（必須・空は不可）
- --judgment   await_staff / no_reply / later（結果の表示に載せるだけ。台帳には書かない）
- 業者台帳     jarvis_kurashift_vendor_list.py が読む。正本は Supabase の kurashift_re_vendors

出力:
- 標準出力に追記後の業者1件の JSON と、worker が読む「KURASHIFT_RESULT:{...}」の1行。
  JSON には業者の連絡先も入るので、公開の場所へ貼らない。
- 終了コード: 0=追記と sync が済んだ・--dry-run／1=業者が無い・note が空／それ以外=sync の終了コード
  （sync だけ失敗した時、追記は済んでいる。やり直すなら vendor_sync だけを動かす）

設定（環境変数。見本は config/kurashift_job_worker.example.env。worker と共用）
------------------------------------------------------------------------------
- KURASHIFT_PYTHON  sync を動かす Python（任意。既定 ~/selenium_env/venv/bin/python。無ければ今の Python）
- JARVIS_VENDOR_LEDGER_BACKEND=supabase と JARVIS_SUPABASE_URL／JARVIS_SUPABASE_SERVICE_ROLE_KEY
  台帳の読み書きに要る（使うのは台帳側のスクリプト。鍵の値はリポに置かない）

画面（headless）:
- ブラウザも Selenium も使わない（selenium_env は共用の Python 環境の名前）。画面なし・ロック中でも動く。

テスト: python -m unittest scripts/tests/test_jarvis_kurashift_re_vendor_judgment.py（台帳・ネット・子プロセスなし）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PY = "~/selenium_env/venv/bin/python"


def sync_python() -> str:
    """sync を動かす Python。KURASHIFT_PYTHON → ホーム直下の既定。その場所に無ければ今の Python。"""
    raw = (os.environ.get("KURASHIFT_PYTHON") or "").strip()
    py = Path(raw or DEFAULT_PY).expanduser()
    return str(py) if py.exists() else sys.executable


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vendor-id", required=True)
    ap.add_argument("--note", required=True)
    ap.add_argument("--judgment", default="", help="await_staff|no_reply|later（ログ用）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_kurashift_vendor_list import append_vendor_note  # noqa: E402

    out = append_vendor_note(args.vendor_id, args.note, dry_run=args.dry_run)
    # YAML 台帳の日付は date 型になるので文字にして出す
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    if not out.get("ok"):
        return 1

    if args.dry_run:
        print("KURASHIFT_RESULT:" + json.dumps({"append_note": out, "sync": "dry_run"}, ensure_ascii=False, default=str))
        return 0

    sync = subprocess.run(
        [sync_python(), str(REPO / "scripts" / "jarvis_kurashift_vendor_sync.py"), "--apply"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=120,
    )
    log_tail = ((sync.stdout or "") + (sync.stderr or ""))[-4000:]
    if sync.returncode != 0:
        print(log_tail, file=sys.stderr)
        return sync.returncode

    result = {
        "vendor_id": args.vendor_id,
        "judgment": args.judgment or None,
        "append_note": {"ok": True},
        "sync_returncode": sync.returncode,
    }
    print("KURASHIFT_RESULT:" + json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

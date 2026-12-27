#!/usr/bin/env python3
"""Zaim 銀行連携の失敗・残留 stale を Todoist に起票する（要Jarvis連携）。

何をする物か
------------
jarvis_zaim_bank_sync_check.py が残した stale（更新が止まっている口座）の一覧か、呼び出し元が渡した
理由（--reason）をもとに、Todoist のタスクを1件作る。作成は jarvis_todoist_api.py create-task に任せる。
同じ理由・同じ口座の組は、設定した日数のあいだ作り直さない。
**--dry-run を付けないと、実際に Todoist へタスクが入る。**

使い方
------
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  $PY scripts/jarvis_zaim_bank_notify.py --dry-run     # 起票する内容だけ表示（起票も記録もしない）
  $PY scripts/jarvis_zaim_bank_notify.py               # stale があれば起票
  $PY scripts/jarvis_zaim_bank_notify.py --reason otp_required --accounts '<口座の表示名>'
  （$PY は PyYAML を入れた Python。Mac では $HOME/selenium_env/venv/bin/python）

呼び出し元: launchd/zaim_bank_sync_friday_runner.sh（引数なし）と jarvis_zaim_reconnect.py（--reason だけ）。

入力:
- <状態フォルダ>/zaim_bank_sync.json  stale の一覧と summary（読むだけ）
- <状態フォルダ>/zaim_bank_auto.json  前回起票した記録（last_todoist）
- --reason   session_expired / otp_required / stale_persist / update_failed。無ければ stale がある時だけ stale_persist
- --accounts カンマ区切りの口座の表示名。無ければ stale の先頭5件
- --force    重複の抑止と todoist_notify.enabled: false を無視する

出力:
- 標準出力に JSON。起票した時は Todoist のタスク1件と、zaim_bank_auto.json の last_todoist（他の項目は残す）。
- 終了コード: 0=起票した・--dry-run・起票不要（skipped に理由）／それ以外=create-task の終了コード（記録は書かない）

設定（すべて省略可。見本は config/jarvis_zaim_bank_notify.example.env）
----------------------------------------------------------------------
- 起票先は口座の YAML の todoist_notify: enabled／lane（レーン）／label（追加ラベル）／dedupe_days（日数）
- JARVIS_ZAIM_BANK_SYNC_CFG  口座の YAML（既定: <リポ>/config/zaim_bank_sync_watch.yaml）
- JARVIS_ZAIM_STATE_DIR      状態フォルダ（既定: <リポ>/.jarvis_state）
  上の2つは jarvis_zaim_bank_sync_manual.py と同じ名前。jarvis_zaim_bank_sync_check.py はまだ既定の場所に
  固定なので、状態フォルダを変えると stale を見つけられない。普段は変えない。
- JARVIS_PYTHON_MAC          create-task を動かす Python（環境変数 → .env.jarvis_private。既定:
                             $HOME/selenium_env/venv/bin/python → それも無ければ今の Python）
秘密（Todoist のトークン）はここでは読まない。jarvis_todoist_api.py が自分で読む。OTP の値も扱わない。

画面（headless）:
- このスクリプトはブラウザも Selenium も使わない（パスの selenium_env は共用の Python 環境の名前）。
  画面なし・ロック中でも動き、切り替えの設定は要らない。

テスト: python -m unittest scripts/tests/test_jarvis_zaim_bank_notify.py（起票・ネット・ブラウザなし）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]


def _env_path(name: str, default: Path) -> Path:
    raw = (os.environ.get(name) or "").strip()
    return Path(raw).expanduser() if raw else default


CFG_PATH = _env_path("JARVIS_ZAIM_BANK_SYNC_CFG", REPO / "config" / "zaim_bank_sync_watch.yaml")
STATE_DIR = _env_path("JARVIS_ZAIM_STATE_DIR", REPO / ".jarvis_state")
BANK_STATE = STATE_DIR / "zaim_bank_sync.json"
AUTO_STATE = STATE_DIR / "zaim_bank_auto.json"


def task_python() -> str:
    """create-task を動かす Python。JARVIS_PYTHON_MAC → ホーム直下の既定 → 今の Python の順。"""
    try:
        from jarvis_personal_config import personal_value

        raw = personal_value("JARVIS_PYTHON_MAC").strip()
    except (ImportError, ValueError):  # 設定ファイルを読めない時は環境変数だけ見る
        raw = (os.environ.get("JARVIS_PYTHON_MAC") or "").strip()
    py = Path(raw).expanduser() if raw else Path.home() / "selenium_env" / "venv" / "bin" / "python"
    return str(py) if py.is_file() else sys.executable


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_cfg() -> dict[str, Any]:
    return yaml.safe_load(CFG_PATH.read_text(encoding="utf-8")) or {}


def should_skip_dedupe(auto: dict[str, Any], fingerprint: str, days: int) -> bool:
    last = auto.get("last_todoist") or {}
    if str(last.get("fingerprint") or "") != fingerprint:
        return False
    at = str(last.get("at") or "")
    if len(at) < 10:
        return False
    try:
        dt = datetime.fromisoformat(at.replace("+0900", "+09:00"))
    except ValueError:
        return False
    return datetime.now(JST) - dt < timedelta(days=max(1, days))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Zaim 銀行連携の要対応を Todoist に起票する（--dry-run なしは実際に起票）"
    )
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--reason",
        default="",
        help="session_expired / otp_required / stale_persist / update_failed",
    )
    ap.add_argument("--accounts", default="", help="カンマ区切りの口座ラベル／match")
    ap.add_argument("--force", action="store_true", help="dedupe 無視")
    args = ap.parse_args(argv)

    cfg = load_cfg()
    notify = cfg.get("todoist_notify") or {}
    if not notify.get("enabled", True) and not args.force:
        print(json.dumps({"ok": True, "skipped": "todoist_notify.disabled"}))
        return 0

    bank = load_json(BANK_STATE)
    auto = load_json(AUTO_STATE)
    stale = list(bank.get("stale") or [])
    reason = (args.reason or "").strip()
    if not reason:
        if stale:
            reason = "stale_persist"
        else:
            print(json.dumps({"ok": True, "skipped": "nothing_to_notify"}))
            return 0

    labels = []
    if args.accounts.strip():
        labels = [x.strip() for x in args.accounts.split(",") if x.strip()]
    elif stale:
        labels = [str(s.get("label") or s.get("match") or "") for s in stale[:5]]

    fingerprint = f"{reason}|{'|'.join(sorted(labels))}"
    dedupe_days = int(notify.get("dedupe_days") or 5)
    if not args.force and should_skip_dedupe(auto, fingerprint, dedupe_days):
        print(
            json.dumps(
                {"ok": True, "skipped": "dedupe", "fingerprint": fingerprint},
                ensure_ascii=False,
            )
        )
        return 0

    lane = str(notify.get("lane") or "ai_raimo")
    extra_label = str(notify.get("label") or "要Jarvis連携,quick")
    title = f"[Zaim] 銀行連携要対応: {reason}"
    if labels:
        title = f"[Zaim] {reason} · {', '.join(labels[:3])}"
    note = (
        f"reason={reason}\n"
        f"accounts={', '.join(labels) or '—'}\n"
        f"bank_summary={bank.get('summary') or '—'}\n"
        f"next: scripts/jarvis_zaim_reconnect.py --from-stale\n"
        f"（OTP 値はチャットに出さない。env_hint / Messages から Jarvis が読む）"
    )
    comment = (
        "サマリ: Zaim 銀行連携の要再接続／OTP／セッション切れを検知したよ\n"
        "アウトプット:\n"
        "- [運用コマンド Zaim Watch](docs/運用コマンド一覧.md)\n"
        f"- reason: {reason}"
    )

    cmd = [
        task_python(),
        str(REPO / "scripts" / "jarvis_todoist_api.py"),
        "create-task",
        "--lane",
        lane,
        "--title",
        title[:200],
        "--note",
        note[:1500],
        "--label",
        extra_label,
        "--status",
        "オーナー確認",
        "--comment",
        comment,
        "--json",
    ]
    if args.dry_run:
        print(json.dumps({"ok": True, "dry_run": True, "cmd": cmd[2:]}, ensure_ascii=False, indent=2))
        return 0

    proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True)
    out = (proc.stdout or "").strip()
    print(out or proc.stderr)
    if proc.returncode != 0:
        return proc.returncode

    task_id = None
    try:
        task_id = json.loads(out).get("id")
    except Exception:
        pass
    auto["last_todoist"] = {
        "at": now_iso(),
        "fingerprint": fingerprint,
        "reason": reason,
        "task_id": task_id,
        "accounts": labels,
    }
    save_json(AUTO_STATE, auto)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

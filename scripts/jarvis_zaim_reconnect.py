#!/usr/bin/env python3
"""
Zaim 再接続オーケストレーション（P1/P2）。

  「再接続して」→ stale 口座の連携更新 →（任意）CSV → bank_sync_check →（任意）Todoist

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  "${JARVIS_PYTHON_MAC:-python3}" scripts/jarvis_zaim_reconnect.py --dry-run
  "${JARVIS_PYTHON_MAC:-python3}" scripts/jarvis_zaim_reconnect.py --from-stale
  "${JARVIS_PYTHON_MAC:-python3}" scripts/jarvis_zaim_reconnect.py --from-stale --with-csv --notify
  "${JARVIS_PYTHON_MAC:-python3}" scripts/jarvis_zaim_reconnect.py --from-stale --try-otp

OTP 値は標準出力に出さない。--try-otp は manual に渡し、画面へ半自動入力する。
（2026-12-06 アイテム321 P0）--try-otp の事前確認ではコードを取らない。chat.db を開けるか等の
事前点検だけを行い、コードは manual が「更新」を押した後にだけ取る（押す前の古いコードを拾わない）。
画像認証は対象外。bank_sync_manual と CSV は zaim_playwright.lock を共有。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_relogin_gate import account_by_match, normalize_otp_channel, site_id_for  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
# 子スクリプトを動かす Python: JARVIS_PYTHON_MAC → ホーム直下の既定 → 今の Python の順
_PY_ENV = (os.environ.get("JARVIS_PYTHON_MAC") or "").strip()
PY = Path(_PY_ENV).expanduser() if _PY_ENV else Path.home() / "selenium_env" / "venv" / "bin" / "python"
if not PY.is_file():
    PY = Path(sys.executable)
STATE = REPO / ".jarvis_state" / "zaim_bank_sync.json"
CFG = REPO / "config" / "zaim_bank_sync_watch.yaml"
ZAIM_DIR = REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"
CSV_RUNNER = REPO / "launchd" / "zaim_csv_weekly_runner.sh"


def run(cmd: list[str], *, dry: bool) -> int:
    print(f"# {' '.join(cmd)}", file=sys.stderr)
    if dry:
        return 0
    return subprocess.call(cmd, cwd=str(REPO))


def run_capture(cmd: list[str], *, dry: bool) -> tuple[int, str]:
    print(f"# {' '.join(cmd)}", file=sys.stderr)
    if dry:
        return 0, "[]"
    proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True)
    out = (proc.stdout or "").strip()
    if out:
        print(out)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr)
    return proc.returncode, out


def log_relogin(stale_rows: list[dict[str, Any]], result: str, *, dry: bool) -> None:
    """再接続を試した結果を、止まっていた口座ごとに行動の記録へ1行残す（値なし。書けなくても止めない）。"""
    if dry:
        return
    try:
        import jarvis_zaim_link_log as linklog

        cfg = yaml.safe_load(CFG.read_text(encoding="utf-8")) if CFG.is_file() else {}
        run_id = f"reconnect-{datetime.now(linklog.JST).strftime('%Y%m%dT%H%M%S')}"
        for row in stale_rows:
            key = str(row.get("id") or "") or linklog.account_key(str(row.get("match") or row.get("label") or ""), cfg)
            linklog.record(key, "relogin", "request", result, run_id=run_id)
    except Exception as e:  # noqa: BLE001
        print(f"# zaim_link_log skip: {type(e).__name__}", file=sys.stderr)


def preflight_for_stale(*, dry: bool) -> list[dict[str, Any]]:
    """stale 口座のうち SMS/Gmail でコードを受ける口座について、事前点検だけを行う。

    2026-12-06 アイテム321 P0: ここでは **コードを取りにいかない**。ログインを押す前に届くコードは
    無関係な物で、「取れた」と誤記録しうるため。コードの取得は bank_sync_manual が
    「更新」を押した後にだけ行う（jarvis_login_otp）。ここは chat.db を開けるか（フルディスクアクセス）
    などの有無だけを見る。値は扱わない。
    """
    cfg = yaml.safe_load(CFG.read_text(encoding="utf-8")) if CFG.is_file() else {}
    bank = {}
    if STATE.is_file():
        try:
            bank = json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            bank = {}
    reports: list[dict[str, Any]] = []
    sys.path.insert(0, str(REPO / "scripts"))
    import jarvis_login_otp as login_otp
    import jarvis_relogin_audit as audit

    launchd = login_otp.launched_by_launchd()
    run_id = audit.new_run_id("reconnect")
    for row in bank.get("stale") or []:
        match = str(row.get("match") or "")
        label = str(row.get("label") or match)
        acc = account_by_match(cfg, match)
        if not acc:
            continue
        channel = normalize_otp_channel(acc.get("otp_channel"))
        if channel in ("", "none", "off"):
            reports.append({"label": label, "otp": "skipped_no_channel"})
            continue
        if channel not in ("sms_messages", "gmail_api"):
            reports.append(
                {"label": label, "otp": "unsupported_channel", "channel": channel}
            )
            continue
        if dry:
            reports.append({"label": label, "otp": "dry_run", "channel": channel})
            continue
        ok, why = login_otp.preflight(channel)
        audit.record(
            "preflight", run_id=run_id, site=site_id_for(acc, match), step="N03",
            actor="program", check="chat_db" if channel == "sms_messages" else "channel",
            result="ok" if ok else "failed", reason="" if ok else why, launchd=launchd,
        )
        reports.append(
            {"label": label, "otp": "ready" if ok else "preflight_failed",
             "channel": channel, **({} if ok else {"reason": why})}
        )
    return reports


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Zaim reconnect: stale update → check")
    ap.add_argument("--from-stale", action="store_true", default=True)
    ap.add_argument("--all-default", action="store_true", help="DEFAULT_NAMES を更新（stale 無視）")
    ap.add_argument("--with-csv", action="store_true", help="成功後に Mac CSV 週次 runner を実行")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-check", action="store_true")
    ap.add_argument("--notify", action="store_true", help="失敗／残留 stale で Todoist 起票")
    ap.add_argument(
        "--try-otp",
        action="store_true",
        help="OTP が出たら SMS/Gmail 取得→画面入力（値は出さない）。事前点検（コードは取らない）も行う",
    )
    ap.add_argument(
        "--lock-wait",
        type=int,
        default=120,
        help="Playwright 共有ロック待ち秒（CSV と競合時）",
    )
    args = ap.parse_args(argv)

    stale_n = 0
    stale_rows: list[dict[str, Any]] = []
    if STATE.is_file():
        try:
            stale_rows = [r for r in json.loads(STATE.read_text(encoding="utf-8")).get("stale") or [] if isinstance(r, dict)]
            stale_n = len(stale_rows)
        except Exception:
            stale_n = 0
    print(
        json.dumps(
            {
                "phase": "start",
                "stale_n": stale_n,
                "with_csv": args.with_csv,
                "dry_run": args.dry_run,
                "try_otp": args.try_otp,
            },
            ensure_ascii=False,
        ),
        file=sys.stderr,
    )

    otp_reports: list[dict[str, Any]] = []
    if args.try_otp:
        otp_reports = preflight_for_stale(dry=args.dry_run)
        print(json.dumps({"otp_preflight": otp_reports}, ensure_ascii=False), file=sys.stderr)

    manual = [
        str(PY),
        str(REPO / "scripts" / "jarvis_zaim_bank_sync_manual.py"),
    ]
    if args.all_default:
        pass
    else:
        manual.append("--from-stale")
    if args.headless:
        manual.append("--headless")
    if args.try_otp:
        manual.append("--try-otp")
    if args.lock_wait:
        manual.extend(["--lock-wait", str(args.lock_wait)])

    rc, out = run_capture(manual, dry=args.dry_run)
    notify_reason = ""
    log_relogin(stale_rows, {0: "pressed", 2: "session_expired", 3: "otp_required", 4: "lock_busy"}.get(rc, "update_failed"), dry=args.dry_run)
    if rc == 4:
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason": "playwright_lock_busy",
                    "next": "CSV週次と競合。数分後に再実行",
                },
                ensure_ascii=False,
            )
        )
        if args.notify:
            run(
                [
                    str(PY),
                    str(REPO / "scripts" / "jarvis_zaim_bank_notify.py"),
                    "--reason",
                    "update_failed",
                ],
                dry=args.dry_run,
            )
        return 4
    if rc == 2:
        notify_reason = "session_expired"
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason": "session_expired",
                    "next": f"cd {ZAIM_DIR} && {PY} zaim_budget_apply.py --login --login-method email",
                },
                ensure_ascii=False,
            )
        )
        if args.notify:
            run(
                [
                    str(PY),
                    str(REPO / "scripts" / "jarvis_zaim_bank_notify.py"),
                    "--reason",
                    "session_expired",
                ],
                dry=args.dry_run,
            )
        return 2
    if rc == 3:
        notify_reason = "otp_required"
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason": "otp_required",
                    "next": "OTP/画像認証。--try-otp で SMS/Gmail を試し、値は Jarvis が入力（チャット禁止）",
                    "otp_preflight": otp_reports,
                },
                ensure_ascii=False,
            )
        )
        if args.notify:
            run(
                [
                    str(PY),
                    str(REPO / "scripts" / "jarvis_zaim_bank_notify.py"),
                    "--reason",
                    "otp_required",
                ],
                dry=args.dry_run,
            )
        return 3
    if rc != 0 and not args.dry_run:
        notify_reason = "update_failed"
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason": "bank_update_failed",
                    "rc": rc,
                    "next": "OTP/UI 失敗の可能性。Zaim online_accounts を手動確認",
                },
                ensure_ascii=False,
            )
        )
        if args.notify:
            run(
                [
                    str(PY),
                    str(REPO / "scripts" / "jarvis_zaim_bank_notify.py"),
                    "--reason",
                    "update_failed",
                ],
                dry=args.dry_run,
            )
        return rc

    if args.with_csv:
        if not CSV_RUNNER.is_file():
            print(json.dumps({"ok": False, "reason": "csv_runner_missing"}), file=sys.stderr)
            return 1
        crc = run(["/bin/zsh", str(CSV_RUNNER)], dry=args.dry_run)
        if crc != 0 and not args.dry_run:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "csv_export_failed",
                        "rc": crc,
                        "next": "Resource deadlock / ログイン切れをログで確認",
                    },
                    ensure_ascii=False,
                )
            )
            return crc

    if not args.skip_check:
        run(
            [str(PY), str(REPO / "scripts" / "jarvis_zaim_bank_sync_check.py")],
            dry=args.dry_run,
        )
        run(
            [str(PY), str(REPO / "scripts" / "jarvis_situation_watch.py"), "--write"],
            dry=args.dry_run,
        )
        run(
            [
                str(PY),
                str(REPO / "scripts" / "jarvis_dashboard_push.py"),
                "--watch-only",
            ],
            dry=args.dry_run,
        )

    summary: dict[str, Any] = {"ok": True, "stale_before": stale_n, "otp_preflight": otp_reports}
    if STATE.is_file() and not args.dry_run:
        try:
            data = json.loads(STATE.read_text(encoding="utf-8"))
            summary["stale_after"] = len(data.get("stale") or [])
            summary["summary"] = data.get("summary")
            if summary["stale_after"] and args.notify:
                run(
                    [
                        str(PY),
                        str(REPO / "scripts" / "jarvis_zaim_bank_notify.py"),
                        "--reason",
                        "stale_persist",
                    ],
                    dry=False,
                )
        except Exception:
            pass
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

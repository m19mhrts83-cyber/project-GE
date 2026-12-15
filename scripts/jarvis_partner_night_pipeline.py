#!/usr/bin/env python3
"""パートナー連絡整理係・夜枠パイプライン（111）

20:30 以降（または --force）に Mac で:
  ダッシュボードを開く → LINE 公式エクスポート取込 → CHRLINE sync（オプチャ除外）
  → 更新があるときだけ Slack #report（frame=night）

LLM 不使用。公式エクスポートは 15分 poll が新鮮ならスキップして短縮。

例:
  set -a && source .env.jarvis_private && set +a
  python scripts/jarvis_partner_night_pipeline.py --apply --dry-run-slack
  python scripts/jarvis_partner_night_pipeline.py --apply --push
  python scripts/jarvis_partner_night_pipeline.py --force --skip-line --dry-run-slack
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
PY = sys.executable
STATE = REPO / ".jarvis_state" / "partner_111_night.json"
LOCK = REPO / ".jarvis_state" / "partner_111_night.lock"
EXPORT_REMINDER = REPO / ".jarvis_state" / "line_export_reminder.json"
REPORT = REPO / "scripts" / "jarvis_partner_slack_report.py"
POC = REPO / "line_unofficial_poc"
RUN_PATCH = POC / "run_patch.sh"
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
EXPORT_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_line_export"
JST = ZoneInfo("Asia/Tokyo")

_LINE_APPEND_RE = re.compile(r"#\s*やり取り追記:\s*(\d+)\s*件")


def _now() -> datetime:
    return datetime.now(JST)


def _load_state() -> dict:
    if not STATE.is_file():
        return {}
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(data: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _acquire_lock():
    """同時実行防止。取れなければ None（別の夜枠が実行中）。"""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    f = LOCK.open("a+", encoding="utf-8")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _mac_line_running() -> bool:
    try:
        r = subprocess.run(
            [
                "pgrep",
                "-f",
                r"application\.jp\.naver\.line\.mac|/Applications/LINE\.app",
            ],
            capture_output=True,
            check=False,
        )
        return r.returncode == 0
    except OSError:
        return False


def _run_capture(cmd: list[str], *, cwd: Path | None = None) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd or REPO),
        text=True,
        capture_output=True,
        check=False,
    )
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    return int(proc.returncode), out


def _open_dashboard() -> str:
    url = (os.environ.get("JARVIS_DASHBOARD_URL") or "").strip()
    if not url:
        url = "https://jarvis-dashboard-amber.vercel.app/"
    try:
        subprocess.run(["open", url], check=False, timeout=30)
        print(f"📎 dashboard open: {url}")
        return url
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"⚠️ dashboard open failed: {e}", file=sys.stderr)
        return ""


def _parse_line_appended(blob: str) -> int:
    n = 0
    for m in _LINE_APPEND_RE.finditer(blob):
        n += int(m.group(1))
    return n


def _export_poll_fresh(max_age_sec: int = 7200) -> bool:
    """line-export-poll の直近ログ／last_import が新しければ True（再取込スキップ）。"""
    try:
        if EXPORT_REMINDER.is_file():
            data = json.loads(EXPORT_REMINDER.read_text(encoding="utf-8"))
            # routes 内 last_import_at の最新
            newest = None
            for route in (data.get("routes") or {}).values():
                if not isinstance(route, dict):
                    continue
                ts = route.get("last_import_at") or data.get("last_import_at")
                if not ts:
                    continue
                try:
                    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=JST)
                    if newest is None or dt > newest:
                        newest = dt
                except ValueError:
                    continue
            if newest is not None:
                age = (_now() - newest.astimezone(JST)).total_seconds()
                if age <= max_age_sec:
                    return True
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    if EXPORT_LOG_DIR.is_dir():
        logs = sorted(EXPORT_LOG_DIR.glob("poll_*.log"), key=lambda p: p.stat().st_mtime)
        if logs and (time.time() - logs[-1].stat().st_mtime) <= max_age_sec:
            return True
    return False


HISTORY = REPO / ".jarvis_state" / "partner_111_night_history.jsonl"


def build_ops_line(
    *, line_n: int, export_n: int, fails: list[str], notes: list[str]
) -> str | None:
    """スキップ・0件の晩だけ #ops 用の1行を返す。通常（1件以上・失敗なし）は None。

    形は 62_ の報告の型: 【番号 名前：何をする人か】状態｜件｜次
    """
    total = line_n + export_n
    if total > 0 and not fails:
        return None
    head = "【111 パートナー連絡整理・夜：LINEの取込】"
    reasons = list(fails) + list(notes)
    why = "・".join(reasons) if reasons else "新着なし"
    if fails:
        status = "🟡途中" if total > 0 else "🔴止まった"
        nxt = "LINEを閉じて夜枠を再実行" if any("LINE" in f for f in fails) else "ログ確認"
    else:
        status = "0件"
        nxt = "明晩20:30"
    return f"{head}{status}（{why}）｜件:—｜次:{nxt}"


def _record_history(entry: dict) -> None:
    """夜ログが空になっても実績が読めるよう、別ファイルに1晩1行残す（値は件数と理由のみ）。"""
    try:
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        with HISTORY.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"⚠️ history write failed: {e}", file=sys.stderr)


def _ops_notice(
    *,
    line_n: int,
    export_n: int,
    fails: list[str],
    notes: list[str],
    today: str,
    dry: bool,
) -> None:
    text = build_ops_line(line_n=line_n, export_n=export_n, fails=fails, notes=notes)
    _record_history(
        {
            "date": today,
            "line": line_n,
            "export": export_n,
            "fails": fails,
            "notes": notes,
            "ops_line": text,
            "ops_posted": bool(text) and not dry,
        }
    )
    if not text:
        print("# ops: 通常（1件以上・失敗なし）のため #ops は出さない")
        return
    print(f"📎 ops line: {text}")
    if dry:
        print("# ops: dry（--push なし／--dry-run-slack）のため投稿しない")
        return
    script = REPO / "scripts" / "jarvis_slack_webhook_post.py"
    code, _ = _run_capture(
        [PY, str(script), "--channel", "ops", "--agent", "111", "--text", text, "--signal", "off", "--no-fb-footer"]
    )
    if code != 0:
        print(f"⚠️ #ops 投稿失敗 exit={code}", file=sys.stderr)


def _body_gap_notice(*, fails: list[str], dry: bool) -> None:
    """LINE 本文の欠け（読めなかった・打ち切り）を #ops に1行。

    LINE 取込そのものが失敗・スキップした晩は #report の ⚠️（失敗通知）に任せ、ここでは出さない。
    """
    line_failed = [f for f in fails if "line" in f.lower() or "LINE" in f or "run_patch" in f]
    if line_failed:
        print(f"📎 LINE本文の欠け通知: 出さなかった（LINE取込が失敗・スキップ → #report の⚠️に任せる: {line_failed}）")
        return
    try:
        sys.path.insert(0, str(REPO / "scripts"))
        from jarvis_line_body_gap_notice import format_log, load_config, run  # noqa: E402

        result = run(load_config(), push=not dry)
        print(format_log(result))
    except Exception as e:  # 通知の失敗で夜枠を止めない
        print(f"⚠️ LINE本文の欠け通知: 判定できない（{type(e).__name__}: {e}）", file=sys.stderr)


HEARTBEAT_JOB = "launchd:jarvis.partner-111-night"


def _heartbeat(result: str, seen: int | None, note: str | None = None) -> None:
    """定時の見張り（419）へ見た件数を1行。launchd の runner から来た回だけ書く。失敗しても夜枠は変えない。"""
    try:
        sys.path.insert(0, str(REPO / "scripts"))
        from jarvis_heartbeat import beat_if_scheduled  # noqa: E402

        beat_if_scheduled(HEARTBEAT_JOB, result, seen, note)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ heartbeat: 書けなかった（{type(e).__name__}）", file=sys.stderr)


def night_beat(*, line_n: int, export_n: int, fails: list[str]) -> tuple[str, int]:
    """夜枠1回分の (result, seen)。seen はやり取り追記の件数（LINE＋公式エクスポート）。"""
    seen = line_n + export_n
    if fails:
        return "error", seen
    return ("ok" if seen > 0 else "zero"), seen


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="取込を実行（無いと dry）")
    ap.add_argument("--push", action="store_true", help="更新時 Slack #report")
    ap.add_argument("--dry-run-slack", action="store_true")
    ap.add_argument(
        "--force",
        action="store_true",
        help="時刻・当日済みチェックを無視",
    )
    ap.add_argument("--skip-dashboard", action="store_true")
    ap.add_argument("--skip-line", action="store_true")
    ap.add_argument("--skip-export", action="store_true")
    ap.add_argument(
        "--export-fresh-hours",
        type=float,
        default=2.0,
        help="公式エクスポート poll がこの時間以内ならスキップ（既定2h）",
    )
    ap.add_argument(
        "--after-hour",
        type=int,
        default=20,
        help="この時以降（JST）のみ本線（既定20＝20:30窓は分も見る）",
    )
    ap.add_argument("--after-minute", type=int, default=30)
    args = ap.parse_args()

    now = _now()
    today = now.strftime("%Y-%m-%d")
    state = _load_state()

    if not args.force:
        if (now.hour, now.minute) < (args.after_hour, args.after_minute):
            print(
                f"⏭ 夜枠前（いま {now.strftime('%H:%M')} JST / "
                f"開始 {args.after_hour:02d}:{args.after_minute:02d}）"
            )
            return 0
        if state.get("last_ok_date") == today:
            print(f"⏭ 今夜は実施済み（{today}）")
            return 0
        # 自動は1晩1回まで（失敗時に取りこぼし回収が2分おきに QR・ダッシュボードを出し続けないように）
        if state.get("last_attempt_date") == today:
            print(f"⏭ 今夜は試行済み（{today}・失敗）。再実行は --force")
            _heartbeat("zero", 0, "今夜は試行済み")
            return 0

    lock = _acquire_lock()
    if lock is None:
        print("⏭ 別の夜枠が実行中のためスキップ")
        return 0
    if args.apply:
        state.update({"last_attempt_date": today, "last_attempt_at": now.isoformat()})
        _save_state(state)

    fails: list[str] = []
    notes: list[str] = []  # #ops 用の理由（失敗ではないスキップ）
    line_n = 0
    export_n = 0
    rc = 0

    # 既定はダッシュボードを開く（夜の横断入口）。抑止は env / --skip-dashboard
    skip_dash = args.skip_dashboard or os.environ.get(
        "JARVIS_PARTNER_111_SKIP_DASHBOARD", ""
    ).strip() in ("1", "true", "yes")
    if not skip_dash:
        _open_dashboard()
    else:
        print("# dashboard: skipped (JARVIS_PARTNER_111_SKIP_DASHBOARD / --skip-dashboard)")

    # 公式エクスポート — 15分 poll が新鮮ならスキップ（二重取込・時間短縮）
    do_export = args.apply and not args.skip_export
    if do_export and _export_poll_fresh(int(args.export_fresh_hours * 3600)):
        print(
            f"# export: skip（poll が {args.export_fresh_hours}h 以内に新鮮）",
            flush=True,
        )
        do_export = False
        notes.append(f"公式取込は{args.export_fresh_hours:g}h以内に済みで省略")
    if do_export:
        gmail_ex = MANUAL / "line_export_gmail_to_inbox.py"
        inbox_ex = MANUAL / "line_export_inbox_to_yoritoori.py"
        for label, path in (("export_gmail", gmail_ex), ("export_inbox", inbox_ex)):
            if not path.is_file():
                print(f"⚠️ missing {path.name}", file=sys.stderr)
                continue
            code, blob = _run_capture([PY, str(path)], cwd=MANUAL)
            if code != 0:
                fails.append(f"{label} exit={code}")
                rc = code or rc
            for m in re.finditer(r"appended[=:]\s*(\d+)", blob, re.I):
                export_n += int(m.group(1))

    if args.apply and not args.skip_line:
        if _mac_line_running():
            fails.append("Mac版LINE起動中（トークン保護でLINEスキップ）")
            print(
                "# line: Mac版LINE 起動中のためスキップ（トークン保護）",
                file=sys.stderr,
            )
        elif not RUN_PATCH.is_file():
            fails.append("run_patch.sh missing")
            rc = 2
        else:
            cmd = [
                str(RUN_PATCH),
                "chrline_yoritoori_inbox_fetch.py",
                "--allow-qr-login",
                "--skip-open-chat",
            ]
            code, blob = _run_capture(cmd, cwd=POC)
            line_n = _parse_line_appended(blob)
            if code != 0:
                fails.append(f"line exit={code}")
                rc = code or rc
            elif "# CHRLINE sync 失敗:" in blob:
                # 直近補完で取り込みは続くので exit は 0 のまま。ただし報告では失敗として見せる。
                fails.append("line sync失敗（直近補完のみ）")
    elif not args.apply:
        print("# dry: LINE / 公式エクスポートは未実行（--apply で実行）")

    if args.apply and not args.skip_line:
        _body_gap_notice(fails=fails, dry=args.dry_run_slack or not args.push)

    total_line = line_n + export_n
    print(
        f"📎 night_pipeline counts: line={line_n} export={export_n} "
        f"fails={fails or 'なし'}"
    )
    if args.apply:
        _hb_result, _hb_seen = night_beat(line_n=line_n, export_n=export_n, fails=fails)
        _heartbeat(_hb_result, _hb_seen, f"失敗{len(fails)}件" if fails else None)
        _ops_notice(
            line_n=line_n,
            export_n=export_n,
            fails=fails,
            notes=notes,
            today=today,
            dry=args.dry_run_slack or not args.push,
        )

    if not args.push and not args.dry_run_slack:
        if args.apply and not fails:
            state.update(
                {
                    "last_ok_date": today,
                    "last_run_at": now.isoformat(),
                    "last_line": line_n,
                    "last_export": export_n,
                }
            )
            _save_state(state)
        return rc

    if not REPORT.is_file():
        print(f"❌ missing {REPORT}", file=sys.stderr)
        return 2

    # 人間語の失敗＋次の一手（特記があるときだけ next を渡す）
    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_partner_slack_report import format_partner_failures  # noqa: E402

    fail_text, fail_next = format_partner_failures(fails)
    next_arg = fail_next if fails else ""

    report_cmd = [
        PY,
        str(REPORT),
        "--frame",
        "night",
        "--gmail",
        "0",
        "--chatwork",
        "0",
        "--line",
        str(total_line),
        "--failures",
        fail_text,
        "--next",
        next_arg,
    ]
    if args.dry_run_slack:
        report_cmd.append("--dry-run")
        # dry-run では文面確認のためゼロでも表示
        report_cmd.append("--force")
    elif fails and total_line == 0:
        report_cmd.append("--force")

    code, _ = _run_capture(report_cmd)
    if args.apply and (not fails or total_line > 0) and code == 0:
        state.update(
            {
                "last_ok_date": today,
                "last_run_at": now.isoformat(),
                "last_line": line_n,
                "last_export": export_n,
                "last_fails": fails,
            }
        )
        _save_state(state)

    if rc:
        return rc
    return code


if __name__ == "__main__":
    raise SystemExit(main())

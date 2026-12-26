#!/usr/bin/env python3
"""815 俯瞰UI更新サイクル — 投影鮮度確認＋任意 push＋Slack #ops（問題時のみ）。

何をする物か:
  Mac に残る dashboard push のログの新しさ（48時間以内か）と、今回の push の終了コードを見て、
  点検の記録を logs/ に残す。問題がある時だけ Slack #ops に短く知らせる。AI は呼ばない。
  814 の点検は scripts/jarvis_ui_cycle_814.py に分けた（814 Q6=A・2026-12-26）。
  ファイル名は前のまま。中身は 815 を具体化する時に決める。

入力:
  引数なし       点検して logs/ に残すだけ（Slack に出さない）
  --post         要フォローの時だけ #ops に投稿（OK の日は投稿しない）
  --force-post   --post と一緒に使い、OK でも投稿（検証用）
  --dry-run      Slack に出さない。logs/ には書く。--push を付けると push は実際に動くので注意
  --push         先に jarvis_situation_watch.py と jarvis_dashboard_push.py を動かす（本番へ書く）
  --push-rc N    呼び出し元（runner）で動かした push の終了コード。push が落ちた日も点検して知らせる
  読むファイル   ~/Library/Logs/jarvis_dashboard/push_*.log の名前と更新時刻、.jarvis_state/ の控え

出力:
  stdout と、815 の社員フォルダの logs/<日時>_ui_cycle.md（リポ基準）。
  終了コード: 投稿しない時は push の終了コード（無ければ 0）、投稿した時は投稿の終了コード。

設定（環境変数。秘密の値はコード・ログに出さない）:
  JARVIS_PYTHON_MAC            子スクリプトを動かす Python（環境変数 → .env.jarvis_private の順。
                               無ければホーム直下 selenium_env/venv/bin/python、それも無ければ起動した Python）
  JARVIS_UI_CYCLE_DISABLE=1    止める（何も読まず・書かず 0 で終わる）
  このスクリプト自身は秘密を読まない。Slack Webhook や DB の鍵は、.env.jarvis_private を読み込んだ
  環境変数のまま子スクリプトへ渡す。変数名の見本は config/personal.example.env。

画面:
  ブラウザ・Selenium・ロック解除は使わない（selenium_env は Python の置き場の名前だけ）。画面なしで動く。

起動例（定時は launchd/dashboard_push_runner.sh が毎日 12:30 の push の後に呼ぶ）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_ui_cycle_814_815.py
  ~/selenium_env/venv/bin/python scripts/jarvis_ui_cycle_814_815.py --post
  ~/selenium_env/venv/bin/python scripts/jarvis_ui_cycle_814_815.py --push --post

UI の破壊的変更は人が決める。
テスト: scripts/tests/test_jarvis_ui_cycle_814_815.py（子プロセス・ネットワーク・画面なし）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
DEFAULT_PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
LOG815 = (
    REPO
    / "docs/AIエージェントチーム/800_俯瞰UI・投影更新室/815_KURASHIFT更新係/logs"
)

AGENT_LABEL = {"815": "815 KURASHIFT更新"}


def _setting(key: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む（jarvis_personal_config と同じ読み方）。値は出さない。"""
    try:
        from jarvis_personal_config import personal_value  # noqa: PLC0415

        return (personal_value(key) or "").strip()
    except Exception:  # noqa: BLE001 — 読めない時は環境変数だけ
        return (os.environ.get(key) or "").strip()


def _py() -> str:
    """子スクリプトの Python。設定 JARVIS_PYTHON_MAC → ホーム直下の既定 → 起動した Python の順。"""
    v = _setting("JARVIS_PYTHON_MAC")
    py = Path(v).expanduser() if v else DEFAULT_PY
    return str(py) if py.is_file() else sys.executable


def _run(cmd: list[str], *, timeout: int = 300) -> tuple[int, str]:
    try:
        p = subprocess.run(
            cmd,
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, ((p.stdout or "") + ("\n" + p.stderr if p.stderr else "")).strip()


def fetch_sync_meta() -> dict:
    """Best-effort: read sync_meta via dashboard push helper / supabase if available."""
    out: dict = {}
    # Prefer existing state files
    for name in (
        "dashboard_push_last.json",
        "situation_watch_last.json",
        "kurashift_gmail_read_reminder.json",
    ):
        p = REPO / ".jarvis_state" / name
        if p.is_file():
            try:
                out[name] = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                out[name] = {"error": "read_fail"}
    # Log dir freshness
    log_dir = Path.home() / "Library/Logs/jarvis_dashboard"
    if log_dir.is_dir():
        logs = sorted(log_dir.glob("push_*.log"), key=lambda x: x.stat().st_mtime, reverse=True)
        if logs:
            out["last_dashboard_log"] = {
                "name": logs[0].name,
                "mtime": datetime.fromtimestamp(logs[0].stat().st_mtime, tz=JST).isoformat(
                    timespec="seconds"
                ),
            }
    return out


def evaluate(meta: dict, push_rc: int | None) -> tuple[str, str]:
    """Return (overall, reason). overall is OK or 要フォロー…"""
    dash = meta.get("last_dashboard_log") or {}
    mtime = dash.get("mtime") or "—"
    overall = "OK"
    reason = ""
    try:
        if mtime != "—":
            dt = datetime.fromisoformat(str(mtime))
            age_h = (datetime.now(tz=JST) - dt.astimezone(JST)).total_seconds() / 3600
            if age_h > 48:
                overall = "要フォロー（投影ログ48h超）"
                reason = f"最終 push ログが約{age_h:.0f}h前（{dash.get('name', '—')} @ {mtime}）"
    except Exception:
        pass
    if push_rc is not None and push_rc != 0:
        overall = "要フォロー（push失敗）"
        reason = f"今回 push exit={push_rc}"
    if overall == "OK" and not meta.get("last_dashboard_log"):
        overall = "要フォロー（投影ログなし）"
        reason = "Library/Logs/jarvis_dashboard に push_*.log が無い"
    return overall, reason


def build_message(agent: str, meta: dict, push_rc: int | None) -> str:
    """Full log text (always written to logs/)."""
    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    dash = meta.get("last_dashboard_log") or {}
    mtime = dash.get("mtime") or "—"
    overall, _ = evaluate(meta, push_rc)
    label = AGENT_LABEL[agent]

    lines = [
        f"【{label}】定周期",
        f"- 状態: Phase L サイクル（{now} JST）",
        f"- 判定: {overall}",
        f"- 最終 dashboard push ログ: {dash.get('name', '—')} @ {mtime}",
    ]
    if push_rc is not None:
        lines.append(f"- 今回 push: exit={push_rc}")
    lines.append("- 見てほしい点: Dash/KURASHIFT の鮮度。破壊的UI変更はしない")
    lines.append("- 次: launchd dashboard-push（12:30）。#ops は要フォロー時のみ")
    return "\n".join(lines)


def build_ops_alert(agent: str, meta: dict, push_rc: int | None) -> str | None:
    """Short #ops text when problem; None when OK (skip post)."""
    overall, reason = evaluate(meta, push_rc)
    if overall == "OK":
        return None
    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    label = AGENT_LABEL[agent]
    dash = meta.get("last_dashboard_log") or {}
    lines = [
        f"⚠️ 【ops】{label} — 要確認",
        f"- 判定: {overall}",
        f"- 理由: {reason or '—'}",
        f"- 時刻: {now} JST",
    ]
    if dash.get("name"):
        lines.append(f"- 最終ログ: {dash.get('name')} @ {dash.get('mtime', '—')}")
    lines.append("- 次: Dash/KURASHIFT鮮度を確認。破壊的UI変更はしない")
    return "\n".join(lines)


def post_ops(text: str) -> int:
    code, out = _run(
        [
            _py(),
            str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
            "--channel",
            "ops",
            "--username",
            "815 KURASHIFT更新",
            "--agent",
            "815",
            "--text",
            text,
        ],
        timeout=60,
    )
    print(out)
    return code


def main(argv: list[str] | None = None) -> int:
    if os.environ.get("JARVIS_UI_CYCLE_DISABLE") == "1":
        print("📎 UI cycle: disabled")
        return 0

    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--agent", choices=("815",), default="815")
    push_group = ap.add_mutually_exclusive_group()
    push_group.add_argument("--push", action="store_true", help="jarvis_dashboard_push.py を実行")
    push_group.add_argument(
        "--push-rc",
        type=int,
        default=0,
        help="呼び出し元（runner）で実行した push の終了コード。0 以外なら要フォロー",
    )
    ap.add_argument(
        "--post",
        action="store_true",
        help="Slack #ops に投稿（既定: 要フォロー時のみ）",
    )
    ap.add_argument(
        "--force-post",
        action="store_true",
        help="判定OKでも #ops に投稿（検証用）",
    )
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    # 0（成功）は渡さなかった時と同じ扱い（成功の日の文面と判定を変えない）
    push_rc: int | None = args.push_rc or None
    if args.push:
        py = _py()
        # soft situation_watch then push
        _run([py, str(REPO / "scripts" / "jarvis_situation_watch.py")], timeout=180)
        push_rc, out = _run(
            [py, str(REPO / "scripts" / "jarvis_dashboard_push.py")],
            timeout=300,
        )
        if out:
            print(out[-2000:])

    meta = fetch_sync_meta()
    overall, _ = evaluate(meta, push_rc)
    msg = build_message(args.agent, meta, push_rc)
    alert = build_ops_alert(args.agent, meta, push_rc)
    print(msg)
    if overall == "OK":
        print("\n📎 #ops: 問題なし → 投稿スキップ（logs のみ）")
    else:
        print("\n📎 #ops 投稿予定:\n" + (alert or msg))

    stamp = datetime.now(JST).strftime("%Y%m%d_%H%M%S")
    LOG815.mkdir(parents=True, exist_ok=True)
    (LOG815 / f"{stamp}_ui_cycle.md").write_text(msg + "\n", encoding="utf-8")

    if args.dry_run or not args.post:
        if not args.post:
            print("\n（--post なし → Slack未投稿）")
        return 0 if push_rc in (None, 0) else push_rc

    to_post = msg if args.force_post and alert is None else alert
    if to_post is None:
        print("📎 Slack #ops: skipped (OK)")
        return 0 if push_rc in (None, 0) else push_rc
    return post_ops(to_post)


if __name__ == "__main__":
    raise SystemExit(main())

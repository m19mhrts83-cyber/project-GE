#!/usr/bin/env python3
"""814 の点検（毎日 12:30 の push の後）— 814 の物だけを見て、問題の時だけ Slack #ops。

見るもの: ①今回の push の終了コード ②画面5件の鮮度（sync_meta の *_pushed_at を読むだけ。
目安は Q2=A の 30h・お金系 48h）。読めない時は OK にしない。
/agent-team の鮮度は main を読む毎朝の外側の番人が受け持つ（Mac の写しは遅れることがある）。
Q6=A（2026-12-26 松野さん）で 815 との共有の点検（jarvis_ui_cycle_814_815.py）から分けた。

使い方:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_ui_cycle_814.py --dry-run     # 読むだけ（logs にも書かない・送らない）
  python3 scripts/jarvis_ui_cycle_814.py --post        # logs に残し、問題の時だけ #ops
  （runner からは --push-rc <push の終了コード>）

停止: JARVIS_UI_CYCLE_DISABLE=1
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_dashboard_outer_watch_814 as outer  # noqa: E402
import jarvis_dashboard_trial_814 as trial  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
LOG_DIR = REPO / "docs/AIエージェントチーム/800_俯瞰UI・投影更新室/814_Jarvisダッシュボード更新係/logs"
LABEL = "814 Dash更新"


def evaluate(meta: dict[str, str] | None, reason: str, push_rc: int, now: datetime) -> dict[str, Any]:
    screens = trial.step_screens(meta, reason, now)
    problems = list(screens["problems"])
    if push_rc:
        overall = "要フォロー（push失敗）"
        problems.insert(0, f"今回 push exit={push_rc}")
    elif screens["verdict"] == trial.STALE:
        overall = "要フォロー（画面が古い・確認できない）"
    elif screens["verdict"] == trial.UNKNOWN:
        overall = "要フォロー（画面の鮮度を確認できない）"
    else:
        overall = "OK"
    return {"overall": overall, "problems": problems, "screens": screens["screens"]}


def build_message(r: dict[str, Any], push_rc: int, now: datetime) -> str:
    """logs/ に毎回残す全文。"""
    ok = sum(1 for s in r["screens"] if s["status"] == trial.OK)
    lines = [f"【{LABEL}】定周期", f"- 時刻: {now:%Y-%m-%d %H:%M} JST", f"- 判定: {r['overall']}",
             f"- 画面の鮮度: {ok}/{len(r['screens'])} 件OK"]
    if push_rc:
        lines.append(f"- 今回 push: exit={push_rc}")
    lines += [f"  - {s['id']}: {s['status']}（{s['age_h']}h／目安 {s['max_h']}h）" for s in r["screens"]]
    return "\n".join(lines)


def build_ops_alert(r: dict[str, Any], now: datetime) -> str | None:
    """問題の時の #ops の短い文。OK は None（投稿しない）。"""
    if r["overall"] == "OK":
        return None
    lines = [f"⚠️ 【ops】{LABEL} — 要確認", f"- 判定: {r['overall']}"]
    lines += [f"- {p}" for p in r["problems"]]
    lines.append(f"- 時刻: {now:%Y-%m-%d %H:%M} JST")
    lines.append("- 次: push ログと画面を確認。破壊的UI変更はしない")
    return "\n".join(lines)


def post_ops(text: str) -> int:
    p = subprocess.run([sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
                        "--channel", "ops", "--agent", "814", "--text", text], cwd=str(REPO), timeout=60)
    return p.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="814 の点検（814 の画面だけ）")
    ap.add_argument("--push-rc", type=int, default=0, help="runner で実行した push の終了コード")
    ap.add_argument("--post", action="store_true", help="問題の時だけ Slack #ops に投稿")
    ap.add_argument("--dry-run", action="store_true", help="読むだけ（logs に書かない・送らない）")
    a = ap.parse_args(argv)
    if os.environ.get("JARVIS_UI_CYCLE_DISABLE") == "1":
        print("📎 814 UI cycle: disabled")
        return 0

    now = trial.now_jst()
    meta, reason = outer.fetch_sync_meta(dict(os.environ))
    r = evaluate(meta, reason, a.push_rc, now)
    msg = build_message(r, a.push_rc, now)
    alert = build_ops_alert(r, now)
    print(msg)
    print("\n📎 #ops 投稿予定:\n" + alert if alert else "\n📎 #ops: 問題なし → 投稿スキップ")

    if a.dry_run:
        print("（--dry-run → logs に書かない・Slack未投稿）")
        return a.push_rc
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / f"{now:%Y%m%d_%H%M%S}_ui_cycle.md").write_text(msg + "\n", encoding="utf-8")
    if not a.post or alert is None:
        return a.push_rc
    return post_ops(alert)


if __name__ == "__main__":
    raise SystemExit(main())

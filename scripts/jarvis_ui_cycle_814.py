#!/usr/bin/env python3
"""814 の点検（毎日 12:30 の push の後・本番）— 814 の物だけを見て、異常の時だけ Slack #ops。

見るもの: ①今回の push の終了コード ②push ログの穴（直近3日。抜けた日・0バイト・終了行なし・終了コード非0）
③画面5件の鮮度（sync_meta の *_pushed_at を読むだけ。Q2=A の 30h・お金系 48h）
④/agent-team の同期の鮮度（Q4=A の 8日）。部品は jarvis_dashboard_trial_814.py。
#ops に出すのは failed（push 失敗・新しい穴・古い）と、読めない時だけ（5行まで）。
正常・既知の穴だけの日は出さない（Q8=B）。結果は ~/git-repos/.jarvis_state/814/ に残す。
新しい定時は無い（launchd dashboard-push の runner が呼ぶ）。
Q6=A（2026-12-26 松野さん）で 815 との共有の点検（jarvis_ui_cycle_814_815.py）から分けた。

使い方:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_ui_cycle_814.py --dry-run     # 読むだけ（何も書かない・送らない）
  python3 scripts/jarvis_ui_cycle_814.py --post        # 記録を残し、異常の時だけ #ops
  （runner からは --push-rc <push の終了コード> --current-log <今回の push ログ>）

既知の穴の記録（known_holes.json）は --post の回で、知らせが届いた（か知らせる物が無い）時だけ進める。
停止: JARVIS_UI_CYCLE_DISABLE=1
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_dashboard_outer_watch_814 as outer  # noqa: E402
import jarvis_dashboard_trial_814 as trial  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
LOG_DIR = REPO / "docs/AIエージェントチーム/800_俯瞰UI・投影更新室/814_Jarvisダッシュボード更新係/logs"
LABEL = "814 Dash更新"
# 投稿側が「判定:」の行を1つ足すので、本文は4行まで（届く形で5行）
ALERT_MAX_LINES = 4


def agent_team_on_main() -> Any:
    """Mac の写しが main より遅れている時の控え。origin/main の同じファイルを読むだけ（通信しない）。"""
    rel = trial.AGENT_TEAM_STATE.relative_to(trial.REPO).as_posix()
    try:
        p = subprocess.run(["git", "show", f"origin/main:{rel}"], cwd=str(REPO), capture_output=True,
                           text=True, timeout=30)
        return json.loads(p.stdout) if p.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def evaluate(now: datetime, push_rc: int, state_dir: Path, env: dict[str, str], *,
             current_log: str | None = None, log_dir: Path | None = None,
             agent_team_path: Path | None = None,
             fetch_meta: Callable[[dict[str, str]], tuple[dict[str, str] | None, str]] | None = None,
             fallback: Callable[[], Any] | None = None) -> dict[str, Any]:
    """点検して結果を返す（何も書かない）。problems は #ops に出す物だけ（既知の穴は入れない）。"""
    name = Path(current_log).name if current_log else None
    result = trial.run_trial(
        state_dir, now, {}, log_dir=log_dir or trial.DEFAULT_PUSH_LOG_DIR,
        agent_team_path=agent_team_path or trial.AGENT_TEAM_STATE,
        fetch_meta=lambda _: (fetch_meta or outer.fetch_sync_meta)(env),
        trigger="launchd 12:30 の push の後", mode="operate",
        current_log=(name, push_rc) if name else None,
        agent_team_fallback=fallback or agent_team_on_main)
    steps = {s["step"]: s for s in result["steps"]}
    n06, n07, n08 = steps["n06"], steps["n07"], steps["n08"]

    problems: list[str] = []
    if push_rc:
        problems.append(f"今回 push exit={push_rc}")
    if n06.get("known_error"):
        problems.append(f"既知の穴の記録が読めない（{n06['known_error']}）")
    # 新しい穴だけ。今回の push 失敗は上の行で言うので重ねない
    today = now.strftime("%Y%m%d")
    new = {k.split(":")[0] for k in n06.get("new_holes") or [] if not (push_rc and k == f"{today}:bad_exit")}
    if n06["verdict"] == trial.UNKNOWN:
        problems += n06["problems"]
    else:
        problems += [p for p in n06["problems"] if p.split(":")[0] in new]
    problems += n07["problems"] + n08["problems"]

    if push_rc:
        overall = "要フォロー（push失敗）"
    elif problems:
        overall = "要フォロー"
    elif n06["verdict"] == trial.KNOWN:
        overall = "OK（既知の穴だけ）"
    else:
        overall = "OK"
    if push_rc:
        result["status"] = "failed"
    result["summary"]["notify_ops"] = bool(problems)
    steps_n05 = {"step": "n05", "state": "executed", "overall": overall, "push_rc": push_rc}
    result["steps"] = sorted(result["steps"] + [steps_n05], key=lambda s: s["step"])
    return {"overall": overall, "problems": problems, "screens": n07["screens"], "result": result}


def build_message(r: dict[str, Any], push_rc: int, now: datetime) -> str:
    """logs/ に毎回残す全文。"""
    ok = sum(1 for s in r["screens"] if s["status"] == trial.OK)
    lines = [f"【{LABEL}】定周期", f"- 時刻: {now:%Y-%m-%d %H:%M} JST", f"- 判定: {r['overall']}",
             f"- 画面の鮮度: {ok}/{len(r['screens'])} 件OK"]
    verdicts = r["result"]["summary"]["verdicts"]
    lines.append(f"- push ログ: {verdicts['n06']}｜/agent-team: {verdicts['n08']}")
    if push_rc:
        lines.append(f"- 今回 push: exit={push_rc}")
    lines += [f"  - {s['id']}: {s['status']}（{s['age_h']}h／目安 {s['max_h']}h）" for s in r["screens"]]
    lines += [f"- {p}" for p in r["result"]["summary"].get("problems") or []]
    return "\n".join(lines)


def build_ops_alert(r: dict[str, Any], now: datetime) -> str | None:
    """異常の時の #ops の短い文（届く形で5行まで）。異常が無ければ None（投稿しない）。"""
    problems = r["problems"]
    if not problems:
        return None
    room = ALERT_MAX_LINES - 2  # 見出しと「次」の行
    shown = problems if len(problems) <= room else problems[:room - 1] + [f"ほか{len(problems) - room + 1}件"]
    lines = [f"⚠️ 【ops】{LABEL} — {r['overall']}（{now:%m/%d %H:%M}）"]
    lines += [f"- {p}" for p in shown]
    lines.append("- 次: push ログと画面を確認（全件は .jarvis_state/814/latest.json）")
    return "\n".join(lines)


def post_ops(text: str) -> int:
    """届いたら 0。時間切れ・起動できないは 1（落とさず、記録まで進める）。"""
    try:
        p = subprocess.run([sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
                            "--channel", "ops", "--agent", "814", "--text", text], cwd=str(REPO), timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"#ops 投稿に失敗（{type(e).__name__}）", file=sys.stderr)
        return 1
    return p.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="814 の点検（814 の物だけ）")
    ap.add_argument("--push-rc", type=int, default=0, help="runner で実行した push の終了コード")
    ap.add_argument("--current-log", help="runner が書いている今回の push ログ（終了行がまだ無い）")
    ap.add_argument("--state-dir", type=Path,
                    default=Path(os.environ.get("DASH814_STATE_DIR", trial.DEFAULT_STATE)))
    ap.add_argument("--post", action="store_true", help="異常の時だけ Slack #ops に投稿")
    ap.add_argument("--dry-run", action="store_true", help="読むだけ（何も書かない・送らない）")
    a = ap.parse_args(argv)
    if os.environ.get("JARVIS_UI_CYCLE_DISABLE") == "1":
        print("📎 814 UI cycle: disabled")
        return 0

    now = trial.now_jst()
    try:
        r = evaluate(now, a.push_rc, a.state_dir, dict(os.environ), current_log=a.current_log)
    except Exception as e:  # noqa: BLE001 — 点検が落ちて無言になるのを防ぐ（種類だけ出す）
        alert = f"⚠️ 【ops】{LABEL} — 点検そのものが失敗（{type(e).__name__}）"
        print(alert)
        if a.post and not a.dry_run:
            post_ops(alert)
        return 1
    msg = build_message(r, a.push_rc, now)
    alert = build_ops_alert(r, now)
    print(msg)
    print("\n📎 #ops 投稿予定:\n" + alert if alert else "\n📎 #ops: 異常なし → 投稿スキップ")

    if a.dry_run:
        print("（--dry-run → 何も書かない・Slack未投稿）")
        return a.push_rc
    post_rc = post_ops(alert) if a.post and alert else 0
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / f"{now:%Y%m%d_%H%M%S}_ui_cycle.md").write_text(msg + "\n", encoding="utf-8")
        a.state_dir.mkdir(parents=True, exist_ok=True)
        # 届かなかった穴は「既知」にしない（次の回にもう一度知らせる）
        trial.save_run(r["result"], a.state_dir, update_known=a.post and post_rc == 0)
    except Exception as e:  # noqa: BLE001 — 種類だけ出す（パス・値は出さない）
        failed = f"⚠️ 【ops】{LABEL} — 記録の書き込みに失敗（{type(e).__name__}）"
        print(failed)
        if a.post:
            post_ops(failed)
        return 1
    return post_rc or a.push_rc


if __name__ == "__main__":
    raise SystemExit(main())

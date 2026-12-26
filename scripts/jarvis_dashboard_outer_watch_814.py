#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""814 外側の番人（GHA 毎朝）— 本番の画面の鮮度を「読むだけ」で確かめ、古い時だけ #ops に出す。

  python3 scripts/jarvis_dashboard_outer_watch_814.py            # 読んで判定だけ（投稿しない）
  python3 scripts/jarvis_dashboard_outer_watch_814.py --post     # 古い／読めない時だけ #ops へ（正常は黙る）

読む物: Supabase sync_meta の画面別 *_pushed_at（GET の select だけ。書かない）。
古い線・画面の一覧は jarvis_dashboard_trial_814.SCREENS（Mac 内の試運転と同じ。triage/watch/cards 30h・
お金系の finance/subscriptions 48h＝Q2=A 決定）。Mac のログには依存しない＝Mac が止まっても気づく（Q1=B）。
/agent-team（実装状況ページ）の鮮度も見る（Q4=A）: checkout した main の agentTeamSyncState.json を読むだけ。
目安は t.AGENT_TEAM_MAX_H（8日）。同期そのもの（GHA agent-team-sync の週1）は変えない。
読めない（鍵なし・通信失敗・時刻なし）は「問題なし」にせず、異常として出す。
秘密: JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY / SLACK_WEBHOOK_AI_TEAM_OPS（値は出さない）。
停止: JARVIS_DASHBOARD_OUTER_WATCH_814_DISABLE=1
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_dashboard_trial_814 as t  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def fetch_sync_meta(env: dict[str, str], opener: Callable[..., Any] = urllib.request.urlopen
                    ) -> tuple[dict[str, str] | None, str]:
    """sync_meta を GET で読むだけ。失敗時は (None, 理由)。URL・鍵は出さない。"""
    url = (env.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (env.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None, "鍵なし（JARVIS_SUPABASE_URL / SERVICE_ROLE_KEY が未設定）"
    keys = ",".join(s["key"] for s in t.SCREENS)
    q = urllib.parse.urlencode({"select": "key,value,updated_at", "key": f"in.({keys})"})
    req = urllib.request.Request(f"{url}/rest/v1/sync_meta?{q}", method="GET",
                                 headers={"apikey": key, "Authorization": f"Bearer {key}"})
    try:
        with opener(req, timeout=30) as r:
            rows = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001 — 種類だけ記録
        return None, f"読めない:{type(e).__name__}"
    if not isinstance(rows, list):
        return None, "読めない:形式が違う"
    return {r["key"]: (r.get("updated_at") or r.get("value") or "") for r in rows if "key" in r}, "ok"


def evaluate(meta: dict[str, str] | None, reason: str, now: datetime,
             agent_team_path: Path = t.AGENT_TEAM_STATE) -> dict[str, Any]:
    n07 = t.step_screens(meta, reason, now)
    n08 = t.step_agent_team(agent_team_path, now)
    verdicts = (n07["verdict"], n08["verdict"])
    verdict = t.STALE if t.STALE in verdicts else (t.UNKNOWN if t.UNKNOWN in verdicts else t.OK)
    return {"verdict": verdict, "problems": n07["problems"] + n08["problems"], "screens": n07["screens"],
            "screen_problems": n07["problems"], "agent_team": n08,
            "notify": verdict != t.OK}  # 正常だけ黙る。古い・読めないは出す


def build_message(r: dict[str, Any]) -> str:
    screens, team = r["screen_problems"], r["agent_team"]["problems"]
    lines = ["【814 ダッシュボードの画面が古い・確認できない（毎朝の外側の番人）】",
             "判定: 🔴 Mac の外から読んだ画面の更新時刻が目安を超えた、または読めない"]
    lines += [f"・{p}" for p in r["problems"]]
    checks = []
    if screens:
        checks.append("Mac の push（12:30）と画面")
    if team:
        checks.append("GitHub の agent-team-sync（土曜の週1）")
    lines.append(f"読むだけ・書き込み0。直す前に {'、'.join(checks)}を確認")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="814 外側の番人（読むだけ）")
    ap.add_argument("--post", action="store_true", help="古い／読めない時だけ #ops へ（既定は判定だけ）")
    a = ap.parse_args(argv)
    if os.environ.get("JARVIS_DASHBOARD_OUTER_WATCH_814_DISABLE", "").strip() in ("1", "true", "yes"):
        print("814 outer watch: disabled")
        return 0
    now = t.now_jst()
    meta, reason = fetch_sync_meta(dict(os.environ))
    r = evaluate(meta, reason, now)
    for s in r["screens"]:
        print(f"{s['id']}: {s['status']} age_h={s['age_h']} max_h={s['max_h']}")
    team = r["agent_team"]
    print(f"agent-team: {team['verdict']} age_h={team['age_h']} max_h={t.AGENT_TEAM_MAX_H}")
    if not r["notify"]:
        print("正常（黙る）")
        return 0
    msg = build_message(r)
    print("--- 投稿文 ---\n" + msg)
    if not a.post:
        return 0
    if not os.environ.get("SLACK_WEBHOOK_AI_TEAM_OPS"):
        print("SLACK_WEBHOOK_AI_TEAM_OPS が無い（#report に落とさず止める）", file=sys.stderr)
        return 1
    p = subprocess.run([sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
                        "--channel", "ops", "--agent", "814", "--text", msg], cwd=REPO)
    return 0 if p.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

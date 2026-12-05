#!/usr/bin/env python3
"""Orca のボット一覧（大佐・隊長・スペシャリスト）を config/orca_bots.json へ書き出す.

CI からは orca を呼べないので、Mac で `orca bot list --json` を読み、
公開してよい項目（番号・名前・持ち場・担当する室・休止中か）だけをリポに置く。
SOUL.md の本文（specialty）は取引先名などが混じりうるため書き出さない。

使い方:
  python scripts/jarvis_orca_bots_export.py            # 書き出しだけ（中身が同じなら触らない）
  python scripts/jarvis_orca_bots_export.py --check    # ずれていれば終了コード1
  python scripts/jarvis_orca_bots_export.py --open-pr  # 変化があれば origin/main から枝を切って PR

ボット名の形: 「★000特命_シャア大佐」「100連絡・物件動向_こんぶ隊長」「001DX・AI教育_ジョナサン」
  000 → team_lead（隊長たちの上） / X00 → captain（room=X00） / 00X → specialist
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "config" / "orca_bots.json"
OUT_REL = "config/orca_bots.json"
DASH_REL = "apps/jarvis-dashboard/data/agentTeam.json"
JST = ZoneInfo("Asia/Tokyo")
NAME_RE = re.compile(r"^[★☆\s]*(\d{3})\s*([^_＿]*)[_＿](.+)$")


def parse_bot(name: str, paused: bool) -> dict | None:
    m = NAME_RE.match(name.strip())
    if not m:
        return None
    code, area, nick = m.group(1), m.group(2).strip(), m.group(3).strip()
    if code == "000":
        kind, room = "team_lead", ""
    elif code.endswith("00"):
        kind, room = "captain", code
    elif code.startswith("00"):
        kind, room = "specialist", ""
    else:
        kind, room = "other", ""
    return {
        "code": code,
        "name": name.strip(),
        "nickname": nick,
        "area": area,
        "kind": kind,
        "room": room,
        "paused": bool(paused),
    }


def read_orca_bots() -> list[dict]:
    exe = shutil.which("orca")
    if not exe:
        raise SystemExit("orca コマンドが見つかりません（Mac の Orca で実行してください）")
    res = subprocess.run(
        [exe, "bot", "list", "--json"], capture_output=True, text=True, check=False
    )
    if res.returncode != 0:
        raise SystemExit(f"orca bot list に失敗: {res.stderr.strip()[:300]}")
    raw = json.loads(res.stdout)
    bots = ((raw.get("result") or {}).get("bots")) or []
    out = []
    skipped = []
    for b in bots:
        parsed = parse_bot(str(b.get("name") or ""), bool(b.get("paused")))
        if parsed:
            out.append(parsed)
        else:
            skipped.append(str(b.get("name") or ""))
    if skipped:
        print(f"  番号つきでない名前は書き出さない: {len(skipped)}件", file=sys.stderr)
    if not out:
        # 読取失敗を「ボットなし」と扱わない
        raise SystemExit("ボットが1件も読めませんでした。書き出しを中止します")
    return sorted(out, key=lambda x: x["code"])


def build(bots: list[dict], prev: dict | None) -> dict:
    exported_at = datetime.now(JST).isoformat(timespec="seconds")
    if isinstance(prev, dict) and prev.get("bots") == bots and prev.get("exported_at"):
        exported_at = prev["exported_at"]  # 中身が同じなら日付も据え置く（無駄な差分を出さない）
    return {
        "exported_at": exported_at,
        "source": "orca bot list --json（scripts/jarvis_orca_bots_export.py）",
        "note": "番号・名前・持ち場・担当する室だけ。SOUL.md の本文は公開リポに載せない",
        "bots": bots,
    }


def load_prev(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def open_pr(bots: list[dict]) -> int:
    """作業中の checkout を汚さないよう、一時 worktree（origin/main）で書き出し→同期→PR."""
    git("fetch", "origin", "main", "--quiet", cwd=REPO)
    tmp = Path(tempfile.mkdtemp(prefix="orca-bots-"))
    wt = tmp / "wt"
    stamp = datetime.now(JST).strftime("%Y%m%d-%H%M")
    branch = f"chore/orca-bots-{stamp}"
    git("worktree", "add", "-b", branch, str(wt), "origin/main", cwd=REPO)
    try:
        out = wt / OUT_REL
        payload = build(bots, load_prev(out))
        if out.is_file() and out.read_text(encoding="utf-8") == dump(payload):
            print("  変化なし（PR は作りません）")
            return 0
        out.write_text(dump(payload), encoding="utf-8")
        subprocess.run(
            [sys.executable, "scripts/jarvis_agent_team_status_sync.py", "--dashboard-only"],
            cwd=wt,
            check=True,
        )
        git("add", OUT_REL, DASH_REL, cwd=wt)
        git(
            "commit",
            "-m",
            "chore(agent-team): Orca ボット一覧を更新（隊長・スペシャリスト）",
            cwd=wt,
        )
        git("push", "-u", "origin", branch, cwd=wt)
        body = (
            "Orca の `orca bot list` から書き出した隊長・スペシャリストの一覧を更新し、"
            "ダッシュの agentTeam.json を再生成しました（自動）。\n\n"
            "- 書き出し: scripts/jarvis_orca_bots_export.py --open-pr\n"
            "- 載せる項目: 番号・名前・持ち場・担当する室・休止中か（SOUL 本文は載せない）\n"
        )
        res = subprocess.run(
            [
                "gh", "pr", "create", "--base", "main", "--head", branch,
                "--title", f"chore(agent-team): Orca ボット一覧の更新 {stamp[:8]}",
                "--body", body,
            ],
            cwd=wt, capture_output=True, text=True, check=False,
        )
        print(res.stdout.strip() or res.stderr.strip())
        return 0 if res.returncode == 0 else 1
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=REPO, check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="ずれていれば終了コード1（書かない）")
    ap.add_argument("--open-pr", action="store_true", help="変化があれば一時 worktree で PR を作る")
    args = ap.parse_args()
    bots = read_orca_bots()
    if args.open_pr:
        return open_pr(bots)
    prev = load_prev(OUT)
    payload = build(bots, prev)
    text = dump(payload)
    same = OUT.is_file() and OUT.read_text(encoding="utf-8") == text
    kinds = {k: sum(1 for b in bots if b["kind"] == k) for k in ("team_lead", "captain", "specialist")}
    print(f"  orca bots: 大佐{kinds['team_lead']} / 隊長{kinds['captain']} / スペシャリスト{kinds['specialist']}")
    if args.check:
        print("  ✓ 一致" if same else "  ✗ config/orca_bots.json が古い")
        return 0 if same else 1
    if same:
        print("  変化なし")
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"  wrote {OUT_REL}（次に jarvis_agent_team_status_sync.py --dashboard-only）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

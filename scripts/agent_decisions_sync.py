#!/usr/bin/env python3
"""判断ログ（Supabase の owner_decisions）から、社員ごとの「採用済みの基準」を読む（社員ビルダー第2弾 2026-12-06）。

「社員を作る」プロンプトの『今回当てはめる、採用済みの基準』に使う。AI は呼ばない。

- 採用済みの基準 = action が rule_accept の行のうち、後から rule_revert で取り消されていない物だけ。
  rule_once（今回だけ）・未判断・提案・見送りは基準にしない（恒久基準にしない）。
- 社員番号は列 employee、無ければ payload.employee で引く。
- 秘密は .env 参照（profile の db.url_env／db.key_env が env の名前。値はチャット・ログに出さない）。
- 読めない時は「読取失敗」と書き、「基準なし（0 件）」と混同しない。写しが無い時は「未取得」。

ダッシュの写し（公開リポに入る）には **基準の本文を入れない**（取引先名・宛先が入りうるため）。
入れるのは decision_id・日付・surface と件数だけ。本文はこの PC で --show で読む。

使い方:
  python scripts/agent_decisions_sync.py               # 読んで写しを作る（apps/jarvis-dashboard/data/agentDecisions.json）
  python scripts/agent_decisions_sync.py --agent 116 --show   # 116 の採用済み基準を本文つきで画面に（書かない）
  python scripts/agent_decisions_sync.py --dry-run     # 写しを書かずに件数だけ
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_profile  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "apps" / "jarvis-dashboard" / "data" / "agentDecisions.json"
JST = ZoneInfo("Asia/Tokyo")
ADOPT = "rule_accept"
REVOKE = "rule_revert"


class ReadFailed(RuntimeError):
    """判断ログが読めない。基準なしとは扱わない。"""


def load_env_file(profile: dict[str, Any]) -> None:
    """profile の secrets.env_file（repo 直下か paths.repo_root からの相対）を env に読む。既にある env は上書きしない。"""
    name = agent_profile.get(profile, "secrets.env_file")
    if not name:
        return
    roots = [REPO]
    root2 = agent_profile.expand_path(agent_profile.get(profile, "paths.repo_root"))
    if root2:
        roots.append(root2)
    for root in roots:
        p = root / name
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip("\"'")
            if k and k not in os.environ:
                os.environ[k] = v
        return


def fetch_rows(profile: dict[str, Any], timeout: float = 20.0,
               query: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """query を渡すと、絞り込みと列を差し替えて同じ読み方（ページ送り・失敗は ReadFailed）で読む。"""
    url_env = agent_profile.get(profile, "db.url_env", "SUPABASE_URL")
    key_env = agent_profile.get(profile, "db.key_env", "SUPABASE_SERVICE_ROLE_KEY")
    base = os.environ.get(url_env, "").rstrip("/")
    key = os.environ.get(key_env, "")
    if not base or not key:
        raise ReadFailed(f"env {url_env}／{key_env} が無い")
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        q = urllib.parse.urlencode({
            **(query or {"select": "id,surface,action,employee,payload,decided_at",
                         "action": f"in.({ADOPT},{REVOKE})"}),
            "order": "id.asc",
            "limit": "1000",
            "offset": str(offset),
        })
        req = urllib.request.Request(
            f"{base}/rest/v1/owner_decisions?{q}",
            headers={"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise ReadFailed(f"HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            raise ReadFailed(type(e).__name__) from None
        if not isinstance(data, list):
            raise ReadFailed("応答の形が想定外")
        rows.extend(data)
        if len(data) < 1000:
            return rows
        offset += 1000


def _employee(row: dict[str, Any]) -> str:
    emp = row.get("employee")
    if emp in (None, ""):
        emp = (row.get("payload") or {}).get("employee")
    return str(emp or "").strip()


def adopted_by_agent(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """社員ごとの採用済み基準。id の順にたどり、rule_revert（payload.rule_id）で同じ rule_id の採用を外す。"""
    live: dict[str, dict[str, Any]] = {}  # キー: 採用行の id
    for r in sorted(rows, key=lambda x: int(x.get("id") or 0)):
        pl = r.get("payload") or {}
        if r.get("action") == REVOKE:
            rid = str(pl.get("rule_id") or "")
            target = str(pl.get("revert_of") or "")
            for k, v in list(live.items()):
                if (rid and v["rule_id"] == rid) or (target and k == target):
                    live.pop(k)
            continue
        if r.get("action") != ADOPT or pl.get("reverted_at") or pl.get("revoked_at"):
            continue
        emp = _employee(r)
        if not emp:
            continue
        live[str(r.get("id"))] = {
            "agent": emp,
            "rule_id": str(pl.get("rule_id") or ""),
            "decision_id": r.get("id"),
            "decided_at": str(r.get("decided_at") or "")[:10],
            "surface": str(r.get("surface") or ""),
            "text": str(pl.get("rule_line") or pl.get("text") or pl.get("note") or ""),
        }
    out: dict[str, list[dict[str, Any]]] = {}
    for v in live.values():
        item = {k: v[k] for k in ("decision_id", "decided_at", "surface", "text")}
        out.setdefault(v["agent"], []).append(item)
    return out


def public_copy(status: str, adopted: dict[str, list[dict[str, Any]]], reason: str = "") -> dict[str, Any]:
    """公開リポに入れる写し。本文は入れない。"""
    return {
        "generated_by": "scripts/agent_decisions_sync.py",
        "read_at": datetime.now(JST).isoformat(timespec="seconds"),
        "status": status,  # ok／read_failed
        "reason": reason,
        "rule": "採用済み＝rule_accept で取り消し（rule_revert）の無い物。rule_once・未判断・提案・見送りは入れない",
        "by_agent": {
            aid: [{k: v for k, v in x.items() if k != "text"} for x in items]
            for aid, items in sorted(adopted.items())
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent")
    ap.add_argument("--show", action="store_true", help="本文つきで画面に出す（書かない）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    profile = agent_profile.load(local=True)
    load_env_file(profile)
    try:
        adopted = adopted_by_agent(fetch_rows(profile))
        status, reason = "ok", ""
    except ReadFailed as e:
        adopted, status, reason = {}, "read_failed", str(e)
    if args.show:
        if status != "ok":
            print(f"読取失敗（{reason}）。基準なしとは扱いません")
            return 1
        items = adopted.get(str(args.agent or ""), []) if args.agent else [x for v in adopted.values() for x in v]
        for x in items:
            print(f"decision_id={x['decision_id']}\t{x['decided_at']}\t{x['surface']}\t{x['text']}")
        print(f"— 採用済み {len(items)} 件")
        return 0
    copy = public_copy(status, adopted, reason)
    if status != "ok" and OUT.is_file():
        # 前回読めた写しを消さない。読めなかった事だけ残す
        prev = json.loads(OUT.read_text(encoding="utf-8"))
        prev["last_attempt"] = {"read_at": copy["read_at"], "status": status, "reason": reason}
        copy = prev
    total = sum(len(v) for v in copy.get("by_agent", {}).values())
    print(f"判断ログ: {status}{'（' + reason + '）' if reason else ''}・採用済み {total} 件・社員 {len(copy.get('by_agent', {}))}")
    if not args.dry_run:
        OUT.write_text(json.dumps(copy, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"  写し: {OUT.relative_to(REPO)}")
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())

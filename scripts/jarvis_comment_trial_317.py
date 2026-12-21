#!/usr/bin/env python3
"""317 コメント起動の試運転。GET と既存キャッシュの読取だけ。

python3 scripts/jarvis_comment_trial_317.py trial [--sample]
本番 dispatch の main は呼ばない。受領・実行・heartbeat・処理済更新・投稿なし。
既存分類器の候補数を観測するだけで、自動実行を許可する判定には使わない。
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_comment_dispatch as base
from jarvis_slack_report_fb_poll import is_pending

DEFAULT_STATE = Path.home() / "git-repos/.jarvis_state/317"
DEFAULT_FB = Path.home() / "git-repos/.jarvis_state/slack_report_fb.json"
LIMIT = 100
SAMPLE = [
    {"event_data": {"content": "状態教えて"}},
    {"event_data": {"content": "方針を相談したい"}},
    {"event_data": {"content": "確認のみ"}},
    {"event_data": {"content": "【318】記録"}},
]


def fetch_notes():
    """既存の接続部品を GET だけで利用。取得失敗を0件に変えない。"""
    if not base._sb_creds():
        raise RuntimeError("missing_credentials")
    rows = base._sb_req(
        "GET", "todoist_webhook_events?select=event_data"
        "&event_name=eq.note%3Aadded&processed_at=is.null"
        f"&order=created_at.asc&limit={LIMIT}",
    )
    if not isinstance(rows, list):
        raise ValueError("invalid_response")
    return rows


def analyze(rows):
    kinds = Counter()
    ignored = candidates = 0
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("event_data"), dict):
            raise ValueError("invalid_row")
        text = row["event_data"].get("content", "")
        if not isinstance(text, str):
            raise ValueError("invalid_content")
        if base.is_agent_comment(text):
            ignored += 1
            continue
        kinds[base.classify_todoist_comment(text)] += 1
        candidates += int(base.allowlisted(text))
    return {"read": len(rows), "ignored_agent": ignored,
            "human": sum(kinds.values()), "kinds": dict(kinds),
            "allowlist_candidates": candidates}


def read_fb(path):
    """Slack API の再巡回はしない。受領済みキャッシュの未対応件数だけ。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("processed")
    if not isinstance(entries, dict) or any(not isinstance(v, dict) for v in entries.values()):
        raise ValueError("invalid_fb_cache")
    return {"status": "cache_only", "pending": sum(is_pending(v) for v in entries.values()),
            "freshness": "not_verified"}


def run_trial(*, sample=False, state_dir=DEFAULT_STATE, fb_path=DEFAULT_FB):
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    result = {"run_id": run_id, "mode": "dry-run", "sample": sample,
              "status": "ok", "external_writes": 0, "agent_runs": 0,
              "sources": {}, "failures": [], "steps": {}}
    result["steps"] = {f"n{i:02d}": "not_run" for i in range(1, 10)}
    result["steps"].update(n01="executed_manual", n02="executed")
    if base._disabled():
        result["status"] = "skipped_disabled"
        return result
    try:
        rows = SAMPLE if sample else fetch_notes()
        counts = analyze(rows)
        result["sources"]["todoist"] = {"status": "ok", **counts,
                                             "limit_reached": len(rows) >= LIMIT}
        if len(rows) >= LIMIT:
            result["status"] = "partial"
        result["steps"].update(n03="executed_read_only", n04="executed_classification_only")
    except Exception as exc:
        # 例外文・本文・ID・URL・秘密はログへ出さない。
        result["sources"]["todoist"] = {"status": "failed"}
        result["failures"].append("todoist:" + type(exc).__name__)
        result["status"] = "failed"
    try:
        result["sources"]["slack"] = ({"status": "sample", "pending": 1}
                                          if sample else read_fb(fb_path))
    except Exception as exc:
        result["sources"]["slack"] = {"status": "unavailable"}
        result["failures"].append("slack_cache:" + type(exc).__name__)
        if result["status"] == "ok":
            result["status"] = "partial"
    # n05〜n09 の本番操作は実行しない。ローカルの試運転記録と表示は別扱い。
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    target = state_dir / "runs" / (run_id + ("_sample" if sample else "") + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    target.write_text(payload, encoding="utf-8")
    if not sample:
        (state_dir / "latest.json").write_text(payload, encoding="utf-8")
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["trial", "status"])
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    args = ap.parse_args()
    try:
        result = (run_trial(sample=args.sample, state_dir=args.state_dir)
                  if args.command == "trial" else
                  json.loads((args.state_dir / "latest.json").read_text(encoding="utf-8")))
    except Exception as exc:
        print("【317 コメント起動】試運転失敗｜" + type(exc).__name__)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["status"] in ("failed", "partial") else 0


if __name__ == "__main__":
    raise SystemExit(main())

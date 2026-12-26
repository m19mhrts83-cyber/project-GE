#!/usr/bin/env python3
"""514: GET-only DB monitor; optional internal alert and local draft skeleton.

Default dry-run never posts or writes. No lender/partner send facility exists.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
import uuid
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/loan_consult_watch_514.json"
FIELDS = "id,deal_id,status,consulted_on,channel,next_action_due,ask_notes"
PREFIXES = ("【下書きのみ】", "【口頭のみ】", "【準備中】")


def get_rows(cfg, table, fields):
    """Page by stable primary key; never request sensitive business fields."""
    base = os.environ[cfg["supabase_url_env"]].rstrip("/")
    key = os.environ[cfg["supabase_key_env"]]
    size = cfg["page_size"]
    rows = []
    while True:
        query = urlencode({"select": fields, "order": "id.asc", "limit": size, "offset": len(rows)})
        req = Request(f"{base}/rest/v1/{table}?{query}",
                      headers={"apikey": key, "Authorization": f"Bearer {key}"}, method="GET")
        with urlopen(req, timeout=30) as response:
            page = json.load(response)
        rows.extend(page)
        if len(page) < size:
            return rows


def analyze(rows, today, closed):
    overdue, missing, prefix = [], [], []
    consulted = 0
    for row in rows:
        done = bool(row.get("consulted_on") and row.get("channel"))
        consulted += int(done)
        if not done and not (row.get("ask_notes") or "").startswith(PREFIXES):
            prefix.append(row["id"])
        due = row.get("next_action_due")
        if not due:
            missing.append(row["id"])
        elif date.fromisoformat(due) < today and row["status"] not in closed:
            overdue.append((row["id"], due))
    return {"total": len(rows), "consulted": consulted, "overdue": sorted(overdue),
            "missing_due": sorted(missing), "missing_prefix": sorted(prefix)}


def fingerprint(result):
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()


def alert(result, previous):
    abnormal = any(result[k] for k in ("overdue", "missing_due", "missing_prefix"))
    if not abnormal or previous == fingerprint(result):
        return ""
    return "\n".join(["514 融資打診準備・記録の要確認",
                      f"期限切れ {len(result['overdue'])}件／確認日空欄 {len(result['missing_due'])}件",
                      f"未打診の印不足 {len(result['missing_prefix'])}件／打診済み {result['consulted']}件",
                      "対応: KURASHIFTの融資打診記録を確認"])


def draft_text(deal):
    if not deal.get("owner_handed_on") or not (deal.get("owner_handed_ref") or "").strip():
        raise ValueError("explicit owner handoff evidence required")
    date.fromisoformat(deal["owner_handed_on"])
    return ("【下書きのみ】融資相談文の準備用\n"
            "宛先: ［要確認］\n対象: ［要確認］\n"
            "融資についてご相談したく、ご連絡いたします。\n"
            "希望内容: ［要確認］\n添付資料: ［要確認］\n"
            "※未確認欄を確認してから本人が送信を判断する。\n")


def save_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.chmod(0o600)
    tmp.replace(path)


def run(args, cfg):
    from dotenv import load_dotenv
    load_dotenv(Path(cfg["env_file"]).expanduser(), override=False)
    rows = get_rows(cfg, "kurashift_re_loan_consults", FIELDS)
    result = analyze(rows, datetime.now(ZoneInfo(cfg["timezone"])).date(), cfg["closed_statuses"])
    directory = Path(cfg["runtime_dir"]).expanduser()
    state_path = directory / "state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    message = alert(result, state.get("fingerprint"))
    draft = None
    if args.draft_deal_id:
        deal_id = str(uuid.UUID(args.draft_deal_id))
        deals = get_rows(cfg, "kurashift_re_deals", "id,owner_handed_on,owner_handed_ref")
        deal = next(d for d in deals if d["id"] == deal_id)
        draft = draft_text(deal)
    # A diagnostic is opt-in; routine runs stay silent on healthy/unchanged rows.
    if args.summary:
        print(json.dumps({"total": result["total"], "consulted": result["consulted"],
                          **{k: len(result[k]) for k in ("overdue", "missing_due", "missing_prefix")}}, ensure_ascii=False))
    if args.dry_run or not (args.notify or args.write_draft):
        if message:
            print(message)
        return 0
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        message = alert(result, state.get("fingerprint"))
        if args.write_draft:
            if draft is None:
                raise ValueError("draft deal required")
            path = directory / f"draft-{deal_id}-{uuid.uuid4()}.txt"
            path.write_text(draft)
            path.chmod(0o600)
        if args.notify:
            if state.get("pending"):
                raise RuntimeError("notification pending; human delivery check required")
            if message:
                # Persist pending before posting: ambiguous delivery is never auto-retried.
                save_json(state_path, {**state, "pending": True})
                req = Request(os.environ[cfg["slack_webhook_env"]],
                              data=json.dumps({"text": message}).encode(),
                              headers={"Content-Type": "application/json"}, method="POST")
                with urlopen(req, timeout=30) as response:
                    if response.read().strip() != b"ok":
                        raise RuntimeError("Slack did not confirm")
            save_json(state_path, {"fingerprint": fingerprint(result), "pending": False,
                                  "checked_at": datetime.now(ZoneInfo(cfg["timezone"])).isoformat()})
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--summary", action="store_true", help="explicit count-only diagnostic")
    parser.add_argument("--notify", action="store_true", help="changed exceptions to internal #ai-hub only")
    parser.add_argument("--draft-deal-id")
    parser.add_argument("--write-draft", action="store_true")
    args = parser.parse_args()
    try:
        return run(args, json.loads(args.config.read_text()))
    except Exception:
        # Never echo URLs, response bodies, record text or credential-bearing errors.
        print("514 融資打診準備: 取得・検証・保存・通知のいずれかに失敗。成功扱いせず設定と接続を確認。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

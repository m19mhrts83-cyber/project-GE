#!/usr/bin/env python3
"""メール要対応 — 見送り学習（mail_action_skip_mute）の list / unmute / health.

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --list
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --unmute 'from:addr@example.com'
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --health
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --health --notify-ops

正本: docs/Jarvis_メール要対応_Slack操作_20261019.md
社員: 116 メール要対応係
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
MUTE_META_KEY = "mail_action_skip_mute"
HEALTH_NOTIFY_META_KEY = "mail_action_health_notify"
# 同じ健全性アラートの #ops 連投防止（朝バンドル再実行対策）
HEALTH_NOTIFY_COOLDOWN_HOURS = 6
JST = timezone(timedelta(hours=9))


def _sb() -> tuple[str, str] | None:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None
    return url, key


def load_registry() -> dict[str, Any]:
    creds = _sb()
    if not creds:
        return {"threshold": 2, "entries": {}}
    url, key = creds
    req = urllib.request.Request(
        f"{url}/rest/v1/sync_meta?key=eq.{MUTE_META_KEY}&select=value",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            rows = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"# load failed: {e}", file=sys.stderr)
        return {"threshold": 2, "entries": {}}
    if not rows:
        return {"threshold": 2, "entries": {}}
    raw = rows[0].get("value")
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return {"threshold": 2, "entries": {}}
    elif isinstance(raw, dict):
        obj = raw
    else:
        return {"threshold": 2, "entries": {}}
    entries = obj.get("entries") if isinstance(obj.get("entries"), dict) else {}
    th = int(obj.get("threshold") or 2)
    return {"threshold": th if th > 0 else 2, "entries": entries}


def save_registry(reg: dict[str, Any], *, dry_run: bool) -> None:
    if dry_run:
        print("# dry-run: would save registry")
        return
    creds = _sb()
    if not creds:
        raise SystemExit("JARVIS_SUPABASE_URL / SERVICE_ROLE_KEY が必要です")
    url, key = creds
    now = datetime.now(timezone.utc).isoformat()
    body = json.dumps(
        {"key": MUTE_META_KEY, "value": json.dumps(reg, ensure_ascii=False), "updated_at": now}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/rest/v1/sync_meta",
        data=body,
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def normalize_key(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s.startswith("from:"):
        return s
    if "@" in s:
        return f"from:{s}"
    raise SystemExit(f"キー形式が不正です: {raw!r}（from:addr@… または email）")


def cmd_list(reg: dict[str, Any]) -> int:
    entries: dict[str, Any] = reg.get("entries") or {}
    print(f"📎 mail_action_skip_mute  threshold={reg.get('threshold')}  entries={len(entries)}")
    if not entries:
        print("（なし）")
        return 0
    for k, v in sorted(entries.items(), key=lambda x: str(x[0])):
        muted = bool((v or {}).get("muted"))
        skips = int((v or {}).get("skips") or 0)
        last = (v or {}).get("last_at") or ""
        subj = ((v or {}).get("last_subject") or "")[:60]
        flag = "MUTED" if muted else f"streak={skips}"
        print(f"- {k}  {flag}  last={last}  {subj}")
    return 0


def cmd_unmute(reg: dict[str, Any], key: str, *, dry_run: bool) -> int:
    k = normalize_key(key)
    entries: dict[str, Any] = dict(reg.get("entries") or {})
    if k not in entries:
        print(f"見つかりません: {k}")
        return 1
    prev = dict(entries[k] or {})
    entries[k] = {
        **prev,
        "muted": False,
        "skips": 0,
        "last_at": datetime.now(JST).isoformat(timespec="seconds"),
    }
    reg["entries"] = entries
    save_registry(reg, dry_run=dry_run)
    print(f"✅ unmuted: {k}" + (" (dry-run)" if dry_run else ""))
    return 0


def _pending_count() -> int | None:
    creds = _sb()
    if not creds:
        return None
    url, key = creds
    q = (
        f"{url}/rest/v1/triage_items?status=eq.pending"
        f"&select=id&limit=1"
    )
    # count via Prefer
    req = urllib.request.Request(
        f"{url}/rest/v1/triage_items?status=eq.pending&select=id",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Prefer": "count=exact",
            "Range": "0-0",
        },
        method="HEAD",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            cr = r.headers.get("content-range") or ""
            # 0-0/123
            if "/" in cr:
                total = cr.split("/")[-1]
                if total.isdigit():
                    return int(total)
    except Exception:
        pass
    # fallback GET
    req2 = urllib.request.Request(
        f"{url}/rest/v1/triage_items?status=eq.pending&select=id&limit=500",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req2, timeout=30) as r:
            rows = json.loads(r.read().decode("utf-8"))
            return len(rows)
    except Exception as e:
        print(f"# pending count failed: {e}", file=sys.stderr)
        return None


def _parse_from_addr(raw: str) -> str:
    s = (raw or "").strip().lower()
    m = re.search(r"<([^>]+)>", s)
    return (m.group(1) if m else s).strip().lower()


def cmd_close_muted_pending(reg: dict[str, Any], *, dry_run: bool) -> int:
    """ミュート済み From の残 pending を skipped（Dashboard 未読から消す）。"""
    creds = _sb()
    if not creds:
        raise SystemExit("JARVIS_SUPABASE_URL / SERVICE_ROLE_KEY が必要です")
    url, key = creds
    muted_addrs: set[str] = set()
    for k, v in (reg.get("entries") or {}).items():
        if not (v or {}).get("muted"):
            continue
        if str(k).startswith("from:"):
            muted_addrs.add(str(k)[5:].lower())
    if not muted_addrs:
        print("📎 close-muted-pending: ミュート送信者なし")
        return 0
    req = urllib.request.Request(
        f"{url}/rest/v1/triage_items?status=eq.pending&kind=neq.activity"
        f"&select=id,from_email,payload&limit=500",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        rows = json.loads(r.read().decode("utf-8"))
    now = datetime.now(timezone.utc).isoformat()
    closed = 0
    for row in rows or []:
        addr = _parse_from_addr(str(row.get("from_email") or ""))
        if addr not in muted_addrs:
            continue
        rid = str(row.get("id") or "")
        if not rid:
            continue
        pl = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        pl = dict(pl)
        pl["mail_skip_mute_auto"] = {
            "at": now,
            "source": "mute_cli_close",
            "key": f"from:{addr}",
        }
        body = json.dumps(
            {"status": "skipped", "payload": pl, "updated_at": now},
            ensure_ascii=False,
        ).encode("utf-8")
        if dry_run:
            print(f"# dry-run would skip {rid}  from={addr}")
            closed += 1
            continue
        ureq = urllib.request.Request(
            f"{url}/rest/v1/triage_items?id=eq.{urllib.parse.quote(rid, safe='')}",
            data=body,
            method="PATCH",
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            },
        )
        try:
            with urllib.request.urlopen(ureq, timeout=30) as r:
                r.read()
            closed += 1
        except Exception as e:
            print(f"# skip failed {rid}: {e}", file=sys.stderr)
    print(
        f"📎 close-muted-pending: muted_senders={len(muted_addrs)} closed={closed}"
        + (" (dry-run)" if dry_run else "")
    )
    return 0


def _health_fingerprint(issues: list[str]) -> str:
    """件数の微小変動では再通知しないよう、種別だけを鍵にする。"""
    kinds: list[str] = []
    for i in issues:
        if "pending triage" in i:
            kinds.append("pending_high")
        elif "ミュート送信者" in i:
            kinds.append("muted_high")
        else:
            kinds.append(i)
    return "|".join(sorted(set(kinds)))


def _load_health_notify_state() -> dict[str, Any]:
    creds = _sb()
    if not creds:
        return {}
    url, key = creds
    req = urllib.request.Request(
        f"{url}/rest/v1/sync_meta?key=eq.{HEALTH_NOTIFY_META_KEY}&select=value",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            rows = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"# health notify state load skip: {e}", file=sys.stderr)
        return {}
    if not rows:
        return {}
    raw = rows[0].get("value")
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    elif isinstance(raw, dict):
        obj = raw
    else:
        return {}
    return obj if isinstance(obj, dict) else {}


def _save_health_notify_state(state: dict[str, Any]) -> None:
    creds = _sb()
    if not creds:
        return
    url, key = creds
    now = datetime.now(timezone.utc).isoformat()
    body = json.dumps(
        {
            "key": HEALTH_NOTIFY_META_KEY,
            "value": json.dumps(state, ensure_ascii=False),
            "updated_at": now,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/rest/v1/sync_meta",
        data=body,
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()
    except Exception as e:
        print(f"# health notify state save skip: {e}", file=sys.stderr)


def _should_skip_health_notify(issues: list[str]) -> tuple[bool, str]:
    """同一 issues を cooldown 内に再掲しない。JARVIS_MAIL_ACTION_HEALTH_REPOST=1 で強制。"""
    if os.environ.get("JARVIS_MAIL_ACTION_HEALTH_REPOST", "").strip() in {
        "1",
        "true",
        "yes",
    }:
        return False, "repost_env"
    fp = _health_fingerprint(issues)
    state = _load_health_notify_state()
    last_fp = str(state.get("fingerprint") or "")
    last_at = str(state.get("at") or "")
    if last_fp != fp or not last_at:
        return False, fp
    try:
        ts = datetime.fromisoformat(last_at.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_h = (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds() / 3600
        if age_h < HEALTH_NOTIFY_COOLDOWN_HOURS:
            return True, f"same_issues age={age_h:.1f}h"
    except ValueError:
        pass
    return False, fp


def cmd_health(reg: dict[str, Any], *, notify_ops: bool) -> int:
    muted_n = sum(1 for v in (reg.get("entries") or {}).values() if (v or {}).get("muted"))
    pending = _pending_count()
    issues: list[str] = []
    if pending is not None and pending >= 50:
        issues.append(f"pending triage が多い: {pending}")
    if muted_n >= 20:
        issues.append(f"ミュート送信者が多い: {muted_n}")
    print(
        f"📎 116 メール要対応ヘルス"
        f"  pending={pending if pending is not None else '?'}"
        f"  muted={muted_n}"
        f"  threshold={reg.get('threshold')}"
    )
    if not issues:
        print("判定: OK")
        return 0
    for i in issues:
        print(f"⚠️ {i}")
    # 2026-11-13 松野さん: 件数が多いだけ（中身は流し読み・通知が9割）では 🔴 にしない。
    # 件数・ミュート数は 🟡 扱いで #ops には出さず、メールの色は
    # jarvis_night_triage_ops_report.py（パートナー・人のメールが止まったら 🔴）に一本化。
    print("判定: 🟡 件数のみ（#ops には出さない・日曜の週次まとめで片付け）")
    if notify_ops and os.environ.get("JARVIS_MAIL_ACTION_HEALTH_OPS_LEGACY", "").strip() == "1":
        skip, reason = _should_skip_health_notify(issues)
        if skip:
            print(
                f"⏭ #ops notify skip（同一健全性アラートの連投防止）: {reason}",
                file=sys.stderr,
            )
        else:
            text = (
                "【ops】116 メール要対応 — 健全性\n"
                + "\n".join(f"・{i}" for i in issues)
                + "\n参考: scripts/jarvis_mail_action_mute.py --list"
            )
            post = REPO / "scripts" / "jarvis_slack_webhook_post.py"
            if post.is_file():
                subprocess.run(
                    [
                        sys.executable,
                        str(post),
                        "--channel",
                        "ops",
                        "--text",
                        text,
                        "--username",
                        "116 メール要対応",
                        "--agent",
                        "116",
                    ],
                    cwd=str(REPO),
                    check=False,
                )
                _save_health_notify_state(
                    {
                        "fingerprint": _health_fingerprint(issues),
                        "at": datetime.now(timezone.utc).isoformat(),
                        "issues": issues,
                    }
                )
            else:
                print("# notify skipped: jarvis_slack_webhook_post.py なし", file=sys.stderr)
    # 件数だけの 🟡 は正常終了（0）。2 を返すと朝バンドルが毎朝 soft-fail rc=2 を
    # stderr に出し、本物の失敗と見分けがつかなかった（2026-11-25 切り分け）。
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="mail_action_skip_mute list/unmute/health")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--unmute", metavar="KEY", help="from:addr@… または email")
    ap.add_argument("--health", action="store_true")
    ap.add_argument(
        "--close-muted-pending",
        action="store_true",
        help="ミュート済み From の残 pending を skipped（Dashboard 未読から消す）",
    )
    ap.add_argument("--notify-ops", action="store_true", help="health 異常時 #ops")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not (args.list or args.unmute or args.health or args.close_muted_pending):
        ap.print_help()
        return 2
    reg = load_registry()
    rc = 0
    if args.list:
        rc = max(rc, cmd_list(reg))
    if args.unmute:
        rc = max(rc, cmd_unmute(reg, args.unmute, dry_run=args.dry_run))
    if args.close_muted_pending:
        rc = max(rc, cmd_close_muted_pending(reg, dry_run=args.dry_run))
    if args.health:
        rc = max(rc, cmd_health(reg, notify_ops=args.notify_ops))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""メール要対応 — 見送り学習（mail_action_skip_mute）の一覧・解除・片付け・健全性。

何をする物か:
  Slack や Dashboard で見送りが続き「この送り手は出さない」と決めた送信者の記録（Supabase の sync_meta）を、
  見る・解除する。出さない送信者の残った未対応（triage_items の pending）を見送り済みにし、件数の多さも点検する。
  AI は呼ばない。メールの送信・削除・既読付けもしない（Gmail にはつながない）。

使い方（リポの checkout で。標準ライブラリだけなので python3 でも動く）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --check                   # 設定の確認だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --list
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --unmute 'from:<アドレス>' --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --unmute 'from:<アドレス>'  # ★解除を書く
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --close-muted-pending --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --close-muted-pending     # ★見送り済みを書く
  ~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --health --notify-ops     # 朝の Mac 更新と同じ

書き込みの有無（--check 以外は組み合わせてよい）:
  --check                 通信も書き込みもしない。ほかの引数より優先
  --list                  読むだけ
  --unmute                その送信者を解除し、見送りの回数を 0 に戻す。見送り済みにした未対応は戻さない
  --close-muted-pending   出さない送信者の未対応を見送り済みにする（1回に読むのは 500 件まで）
  --health                読むだけ。件数が多い時は 🟡 と出す。--notify-ops を付けても、今は Slack へ出さない
                          （下の JARVIS_MAIL_ACTION_HEALTH_OPS_LEGACY=1 の時だけ #ops へ出す）
  --dry-run               --unmute と --close-muted-pending の書き込みを止める（--health には効かない）

設定（環境変数だけを見る。上の source で入る。値はリポに書かない。名前の一覧は config/personal.example.env）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY   必須（鍵は秘密。表示しない）
  JARVIS_MAIL_ACTION_MUTE_THRESHOLD     何回続けて見送ったら確認を出すか（任意・既定 2）。台帳に値があれば台帳が優先
  JARVIS_MAIL_ACTION_HEALTH_OPS_LEGACY  1 で、件数が多い時に #ops へ出す昔の動きに戻す（任意）
  JARVIS_MAIL_ACTION_HEALTH_REPOST      1 で、同じ内容でも 6 時間を待たずに #ops へ出す（任意・上が 1 の時だけ）
  個人のアドレスやパスの設定は無い。送信者のアドレスは台帳にだけあり、--list などの標準出力に出る（公開の場所に貼らない）。

画面（ブラウザ）:
  使わない。Supabase の API だけなので、launchd・SSH・画面ロック中でも動く（selenium_env は共用の Python 環境の
  名前で、Selenium は使わず、headless の切り替えも要らない）。

終了コード:
  0 最後まで動いた（--health は件数が多い時も、台帳や件数を読めない時も 0。読めない時は「判定: 🟡 未確認」と出す）／
  1 台帳を読めない（--health 以外）・解除する送信者が見つからない・書き込みの失敗・--check で不足あり／
  2 何をするか指定が無い・引数の誤り

呼び出し元: jarvis_morning_mac_refresh.py（--health --notify-ops。終了コードは夜の点検 jarvis_night_precheck_114_116.py が見る）
テスト: scripts/tests/test_jarvis_mail_action_mute.py（ネット・本物の台帳なし）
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
SUPABASE_ENVS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
# Slack 投稿側（jarvis_mail_action_slack_post.py）・Dashboard と同じ名前と既定
THRESHOLD_ENV = "JARVIS_MAIL_ACTION_MUTE_THRESHOLD"
DEFAULT_MUTE_THRESHOLD = 2
JST = timezone(timedelta(hours=9))


def _sb() -> tuple[str, str] | None:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None
    return url, key


def missing_supabase_message() -> str:
    """足りない設定の名前だけを知らせる文（値は出さない）。そろっていれば空。"""
    missing = [name for name in SUPABASE_ENVS if not (os.environ.get(name) or "").strip()]
    if not missing:
        return ""
    return (
        f"設定が足りません: {'・'.join(missing)}（.env.jarvis_private に書き、"
        "set -a && source .env.jarvis_private && set +a をしてから動かしてください）"
    )


def _positive_int(raw: Any) -> int | None:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def default_threshold() -> int:
    return _positive_int(os.environ.get(THRESHOLD_ENV)) or DEFAULT_MUTE_THRESHOLD


def _error_label(e: Exception) -> str:
    """接続先や鍵が混ざりうる例外の本文は出さず、種類と HTTP の番号だけにする。"""
    code = getattr(e, "code", None)
    return f"{type(e).__name__} {code}" if code else type(e).__name__


def load_registry() -> dict[str, Any]:
    """台帳を読む。読めない時は load_error に理由を入れる（空の台帳と取り違えないため）。"""
    reg: dict[str, Any] = {"threshold": default_threshold(), "entries": {}}
    creds = _sb()
    if not creds:
        return {**reg, "load_error": missing_supabase_message()}
    url, key = creds
    try:
        req = urllib.request.Request(
            f"{url}/rest/v1/sync_meta?key=eq.{MUTE_META_KEY}&select=value",
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            rows = json.loads(r.read().decode("utf-8"))
        raw = rows[0].get("value") if rows else None
        obj = json.loads(raw) if isinstance(raw, str) and raw.strip() else raw
    except Exception as e:
        return {**reg, "load_error": f"台帳を読めません: {_error_label(e)}"}
    if not obj:  # まだ1件も学習していない
        return reg
    if not isinstance(obj, dict):
        return {**reg, "load_error": "台帳の形が想定と違います"}
    if isinstance(obj.get("entries"), dict):
        reg["entries"] = obj["entries"]
    reg["threshold"] = _positive_int(obj.get("threshold")) or reg["threshold"]
    return reg


def save_registry(reg: dict[str, Any], *, dry_run: bool) -> None:
    if dry_run:
        print("# dry-run: would save registry")
        return
    creds = _sb()
    if not creds:
        raise SystemExit(missing_supabase_message())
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
        print(f"# pending count failed: {_error_label(e)}", file=sys.stderr)
        return None


def _parse_from_addr(raw: str) -> str:
    s = (raw or "").strip().lower()
    m = re.search(r"<([^>]+)>", s)
    return (m.group(1) if m else s).strip().lower()


def cmd_close_muted_pending(reg: dict[str, Any], *, dry_run: bool) -> int:
    """ミュート済み From の残 pending を skipped（Dashboard 未読から消す）。"""
    creds = _sb()
    if not creds:
        raise SystemExit(missing_supabase_message())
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
    closed = failed = 0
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
            failed += 1
            print(f"# skip failed {rid}: {_error_label(e)}", file=sys.stderr)
    print(
        f"📎 close-muted-pending: muted_senders={len(muted_addrs)} closed={closed}"
        + (f" failed={failed}" if failed else "")
        + (" (dry-run)" if dry_run else "")
    )
    return 1 if failed else 0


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
        print(f"# health notify state load skip: {_error_label(e)}", file=sys.stderr)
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
        print(f"# health notify state save skip: {_error_label(e)}", file=sys.stderr)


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
    unread = [name for name, bad in (("台帳", reg.get("load_error")), ("未対応の件数", pending is None)) if bad]
    issues: list[str] = []
    if pending is not None and pending >= 50:
        issues.append(f"pending triage が多い: {pending}")
    if muted_n >= 20:
        issues.append(f"ミュート送信者が多い: {muted_n}")
    print(
        f"📎 116 メール要対応ヘルス"
        f"  pending={pending if pending is not None else '?'}"
        f"  muted={'?' if reg.get('load_error') else muted_n}"
        f"  threshold={reg.get('threshold')}"
    )
    if not issues:
        # 読めない回を OK と言わない。終了コードは 0 のまま（朝バンドルと夜の点検の動きを変えない）
        print(f"判定: 🟡 未確認（{'・'.join(unread)}を読めない）" if unread else "判定: OK")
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


def check() -> int:
    """設定だけを見る（通信・書き込みなし。値は出さない）。"""
    problem = missing_supabase_message()
    print(f"NG Supabase: {problem}" if problem else "OK Supabase: 設定あり（つながるかは --list で分かる）")
    raw = (os.environ.get(THRESHOLD_ENV) or "").strip()
    if raw and _positive_int(raw) is None:
        print(f"-- {THRESHOLD_ENV}: 1 以上の整数ではないので、既定の {DEFAULT_MUTE_THRESHOLD} を使う")
    return 1 if problem else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="見送り学習の一覧・解除・片付け・健全性（詳しい使い方はファイル先頭の説明）")
    ap.add_argument("--check", action="store_true", help="設定の確認だけ（通信・書き込みなし）")
    ap.add_argument("--list", action="store_true", help="見送り学習の一覧（読むだけ）")
    ap.add_argument("--unmute", metavar="KEY", help="from:addr@… または email")
    ap.add_argument("--health", action="store_true", help="件数の点検（読むだけ）")
    ap.add_argument(
        "--close-muted-pending",
        action="store_true",
        help="ミュート済み From の残 pending を skipped（Dashboard 未読から消す）",
    )
    ap.add_argument("--notify-ops", action="store_true", help="health 異常時 #ops（今は JARVIS_MAIL_ACTION_HEALTH_OPS_LEGACY=1 の時だけ出す）")
    ap.add_argument("--dry-run", action="store_true", help="解除・片付けの書き込みを止める")
    args = ap.parse_args()
    if args.check:
        return check()
    if not (args.list or args.unmute or args.health or args.close_muted_pending):
        ap.print_help()
        return 2
    reg = load_registry()
    rc = 0
    if reg.get("load_error"):
        print(f"# {reg['load_error']}", file=sys.stderr)
        if args.list or args.unmute or args.close_muted_pending:
            print("見送り学習の台帳を読めないので止めました（何も書いていません）", file=sys.stderr)
            args.list = args.unmute = args.close_muted_pending = None
            rc = 1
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

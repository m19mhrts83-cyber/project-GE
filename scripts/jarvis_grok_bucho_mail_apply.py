#!/usr/bin/env python3
"""Grok 部長日報メール → 業者台帳の --mark・探索 YAML を自動反映。

何をする物か:
  部長 Bot が estate の Gmail へ送った、件名に [Grok部長] を含むメールを Gmail API で読み、本文の
  `--mark` 行（送信済みなどの印）と `📎 Jarvis 用（探索追記）` の vendors YAML を業者台帳へ反映する。
  メールの送信・削除はしない。AI は呼ばない。

入力:
  - Gmail: 直近 --days 日の [Grok部長] メール（最大 30 通）
  - 業者台帳: jarvis_kurashift_vendor_list.py が読む先
    （JARVIS_VENDOR_LEDGER_BACKEND=supabase と JARVIS_SUPABASE_* があれば Supabase、無ければ config の YAML）
  - 状態: .jarvis_state/grok_bucho_mail_apply.json（処理済みの message_id と失敗回数）

出力（--apply の時だけ書く）:
  - 業者台帳への反映と、状態ファイルの更新
  - 取込が済んだメールは受信トレイから外し、既読＋ラベル「Grok部長」にする
    （自分発信の機械連絡を要対応判断に出さないため）
  - 同じメールが 3 回続けて失敗したら #ops へ 1 回だけ知らせる（jarvis_slack_webhook_post.py）
  - 印を 1 件以上反映したら jarvis_vendor_outreach_stall_runner.py を呼ぶ（日次の報告。Slack へ出ることがある）
  - 受付窓口への中継（既定オフ。下の設定を参照）
  標準出力の「BUCHO_MAIL_APPLY:」の行に結果の JSON を出す（件名・業者 id を含むので公開の場所に貼らない）。

使い方（リポの checkout で。Google API と PyYAML の入った Python を使う）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_bucho_mail_apply.py --dry-run   # 見るだけ（既定）
  ~/selenium_env/venv/bin/python scripts/jarvis_grok_bucho_mail_apply.py --apply     # 本番の反映
  先に .env.jarvis_private を環境変数へ読み込む（台帳の接続先と Slack の設定を子の処理が環境変数で見るため。
  読み込まずに --apply すると台帳を見つけられず、印の反映が失敗として数えられる）。launchd の朝の更新は読み込み済み。
  --days N     検索日数（既定 14）
  --reprocess  処理済みの message_id ももう一度読む
  --apply と --dry-run を両方付けると --apply として動く。
  --dry-run も Gmail へはつなぐ（token の期限切れなら更新して書き戻す）。

設定（どれも任意。名前の一覧は config/personal.example.env）:
  JARVIS_PYTHON_MAC  子スクリプトを動かす Python。環境変数 → .env.jarvis_private の順に読む
                     （無ければホーム直下 selenium_env/venv/bin/python、それも無ければ起動した Python）
  次は環境変数だけを見る（.env.jarvis_private に書いた値は、上のように読み込んだ時だけ効く）:
  JARVIS_GROK_BUCHO_KEEP_INBOX=1           取込済みメールを受信トレイに残す
  JARVIS_VENDOR_OUTREACH_STALL_DISABLE=1   反映後の stall runner を呼ばない
  JARVIS_GROK_INTAKE_RELAY=1・COMM_INTAKE_URL・COMM_INTAKE_KEY
                                           3 つそろった時だけ、読んだ日報を台帳の受付窓口へ送る

秘密の読み方:
  Gmail の token は 215 のマニュアルフォルダの token_estate.json（公開リポに入れない）。どのアカウントを
  読むかは token で決まり、メールアドレスはコードにも設定にも書かない。COMM_INTAKE_KEY・Supabase の鍵は環境変数。
  token と鍵は表示しない。

画面（ブラウザ）:
  使わない。launchd・SSH からも動く（selenium_env は共用の Python 環境の名前で、Selenium は使わない）。
  token の再認可だけは本人が画面で同意する必要があり、このスクリプトはしない（案内: jarvis_gmail_token_health.py）。

終了コード:
  0 最後まで動いた（個別のメールの失敗は JSON の results と marks_failed で見る）／1 token が無い・
  Gmail へつながらない等の例外／2 引数の誤り

呼び出し元: 朝の Mac 更新（jarvis_morning_mac_refresh.py が --apply で呼ぶ）。
  jarvis_agent_weekly_activity.py は gmail_service() だけを使う。
  状態ファイルは jarvis_vendor_outreach_daily_report.py・jarvis_vendor_outreach_stall_runner.py も読む（場所を変えない）。
テスト: scripts/tests/test_jarvis_grok_bucho_mail_apply.py（ネット・画面・本物の token なし）
  印の反映の細部は test_grok_bucho_mail_*.py が見る。

使用アカウント: estate / Gmail API（受信）
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
STATE_PATH = REPO / ".jarvis_state" / "grok_bucho_mail_apply.json"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]
BUCHO_PREFIX = "[Grok部長]"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {"processed_ids": [], "last_run_at": None}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"processed_ids": [], "last_run_at": None}
        data.setdefault("processed_ids", [])
        return data
    except Exception:
        return {"processed_ids": [], "last_run_at": None}


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state["last_run_at"] = now_iso()
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


FAIL_NOTIFY_THRESHOLD = 3  # 同じメールで連続この回数失敗したら #ops に1回だけ知らせる
SLACK_POST = REPO / "scripts" / "jarvis_slack_webhook_post.py"


def child_python() -> str:
    """子スクリプトの Python。設定 JARVIS_PYTHON_MAC → ホーム直下の既定 → 起動した Python の順。"""
    raw = personal_value("JARVIS_PYTHON_MAC").strip()
    candidates = [Path(os.path.expandvars(raw)).expanduser()] if raw else []
    candidates.append(Path.home() / "selenium_env" / "venv" / "bin" / "python")
    return str(next((p for p in candidates if p.is_file()), sys.executable))


def mail_date_jst(date_header: str) -> str | None:
    """メールの Date ヘッダ → JST の YYYY-MM-DD（読めなければ None＝今日 JST にフォールバック）。"""
    from email.utils import parsedate_to_datetime
    from zoneinfo import ZoneInfo

    try:
        return parsedate_to_datetime(date_header or "").astimezone(ZoneInfo("Asia/Tokyo")).date().isoformat()
    except (TypeError, ValueError):
        return None


def notify_ops(text: str) -> bool:
    """#ops へ1回投稿（既存の webhook 投稿スクリプト経由）。成功なら True。"""
    if not SLACK_POST.is_file():
        return False
    try:
        r = subprocess.run(
            [child_python(), str(SLACK_POST),
             "--channel", "ops", "--text", text, "--username", "Grok部長メール取込", "--agent", "000"],
            cwd=str(REPO), env=os.environ.copy(), capture_output=True, text=True, timeout=60,
        )
        return r.returncode == 0
    except Exception as e:  # noqa: BLE001
        print(f"# grok_bucho ops notify soft-fail: {e}", file=sys.stderr)
        return False


def gmail_service():
    path = MANUAL / "token_estate.json"
    if not path.is_file():
        raise FileNotFoundError(f"token not found: {path}")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        from jarvis_google_token_save import save_creds_keep_scopes
        save_creds_keep_scopes(path, creds)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def decode_body(payload: dict) -> str:
    """Prefer text/plain. HTML is fallback only (avoids &quot; winning over clean --mark notes)."""
    import html as html_lib

    plains: list[str] = []
    htmls: list[str] = []

    def walk(part: dict) -> None:
        mime = (part.get("mimeType") or "").lower()
        body = part.get("body") or {}
        data = body.get("data")
        if data and mime in ("text/plain", "text/html"):
            raw = base64.urlsafe_b64decode(data + "==")
            text = raw.decode("utf-8", errors="replace")
            if mime == "text/html":
                text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
                text = re.sub(r"</p>", "\n", text, flags=re.I)
                text = re.sub(r"<[^>]+>", " ", text)
                text = html_lib.unescape(text)
                text = re.sub(r"[ \t]+", " ", text)
                htmls.append(text)
            else:
                plains.append(text)
        for ch in part.get("parts") or []:
            walk(ch)

    walk(payload)
    chosen = plains if plains else htmls
    return "\n".join(chosen)[:50000]


def header_map(headers: list[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in headers or []:
        out[(h.get("name") or "").lower()] = h.get("value") or ""
    return out


def fetch_bucho_messages(svc, *, days: int, max_results: int) -> list[dict[str, Any]]:
    q = f'subject:"{BUCHO_PREFIX}" newer_than:{days}d'
    res = (
        svc.users()
        .messages()
        .list(userId="me", q=q, maxResults=max_results)
        .execute()
    )
    out: list[dict[str, Any]] = []
    for item in res.get("messages") or []:
        mid = item.get("id")
        if not mid:
            continue
        msg = svc.users().messages().get(userId="me", id=mid, format="full").execute()
        hm = header_map(msg.get("payload", {}).get("headers") or [])
        out.append(
            {
                "id": mid,
                "subject": hm.get("subject", ""),
                "date": hm.get("date", ""),
                "label_ids": list(msg.get("labelIds") or []),
                "body": decode_body(msg.get("payload") or {}),
            }
        )
    return out


BUCHO_LABEL = "Grok部長"


# ------------------------------------------------------------ 台帳の受付窓口への中継（既定オフ）
# JARVIS_GROK_INTAKE_RELAY=1 かつ COMM_INTAKE_URL / COMM_INTAKE_KEY があるときだけ、
# 読んだ日報を POST /api/comm-intake に送る（送り手は鍵で決まる。メール経由は grokmail の鍵を想定）。
# メールの反映（--mark・YAML）はこれまでどおり。中継に失敗しても止めない。


def intake_relay_enabled() -> bool:
    return (
        (os.environ.get("JARVIS_GROK_INTAKE_RELAY") or "").strip().lower() in ("1", "true", "yes", "on")
        and bool((os.environ.get("COMM_INTAKE_URL") or "").strip())
        and bool((os.environ.get("COMM_INTAKE_KEY") or "").strip())
    )


def intake_item_from_mail(msg: dict[str, Any]) -> dict[str, Any]:
    from email.utils import parsedate_to_datetime

    try:
        occurred = parsedate_to_datetime(msg.get("date") or "").astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        occurred = now_iso()
    subject = str(msg.get("subject") or "").strip() or BUCHO_PREFIX
    return {
        "bot_item_id": f"mail:{msg['id']}",
        "kind": "agent",
        "occurred_at": occurred,
        "title": subject[:300],
        "summary": str(msg.get("body") or "")[:4000],
        "refs": {"gmail_message_id": msg["id"], "via": "mail"},
        "source": "Grok部長日報",
    }


def relay_to_intake(items: list[dict[str, Any]]) -> dict[str, Any]:
    """受付窓口へ送る。戻り値は件数だけ（鍵・本文はログに出さない）。"""
    import urllib.error
    import urllib.request

    out: dict[str, Any] = {"sent": 0, "accepted": 0}
    for i in range(0, len(items), 20):
        chunk = items[i : i + 20]
        req = urllib.request.Request(
            (os.environ.get("COMM_INTAKE_URL") or "").strip(),
            data=json.dumps({"items": chunk}, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {(os.environ.get('COMM_INTAKE_KEY') or '').strip()}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                out["sent"] += len(chunk)
                out["accepted"] += int(body.get("accepted") or 0)
                out["status"] = resp.status
        except urllib.error.HTTPError as e:
            out.update({"status": e.code, "error": "http_error"})
            break
        except Exception as e:  # noqa: BLE001
            out["error"] = type(e).__name__
            break
    return out


def _keep_inbox() -> bool:
    return os.environ.get("JARVIS_GROK_BUCHO_KEEP_INBOX", "").strip() in ("1", "true", "yes")


def _bucho_label_id(svc) -> str | None:
    labels = svc.users().labels().list(userId="me").execute().get("labels") or []
    for lb in labels:
        if lb.get("name") == BUCHO_LABEL:
            return lb.get("id")
    created = (
        svc.users()
        .labels()
        .create(
            userId="me",
            body={
                "name": BUCHO_LABEL,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        .execute()
    )
    return created.get("id")


def archive_processed(svc, msg: dict[str, Any], label_id: str | None) -> bool:
    """取込済みの [Grok部長] は自分発信の機械連絡なので受信トレイ・未読から外す（要対応判断に出さない）。"""
    if "INBOX" not in (msg.get("label_ids") or []) and "UNREAD" not in (
        msg.get("label_ids") or []
    ):
        return False
    body: dict[str, Any] = {"removeLabelIds": ["INBOX", "UNREAD"]}
    if label_id:
        body["addLabelIds"] = [label_id]
    svc.users().messages().modify(userId="me", id=msg["id"], body=body).execute()
    return True


def is_scope_error(exc: Exception) -> bool:
    """Gmail API の 403 insufficient scopes（再認可しないと直らない）か。"""
    text = str(exc)
    return "insufficient authentication scopes" in text or "insufficientPermissions" in text


def apply_from_gmail(*, dry_run: bool, days: int, reprocess: bool, notify_fn=None) -> dict[str, Any]:
    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_kurashift_vendor_list import (
        apply_marks_from_text,
        merge_vendors_from_text,
        parse_discovery_yaml_from_text,
        parse_mark_lines,
    )

    notify_fn = notify_fn or notify_ops
    print("使用アカウント: estate / Gmail API（[Grok部長] 受信取込）")

    svc = gmail_service()
    state = load_state()
    processed = set(state.get("processed_ids") or [])
    messages = fetch_bucho_messages(svc, days=days, max_results=30)

    results: list[dict[str, Any]] = []
    total_marks = 0
    total_applied = 0
    total_discovery_parsed = 0
    total_discovery_added = 0

    archived = 0
    label_id: str | None = None
    if not dry_run and not _keep_inbox():
        try:
            label_id = _bucho_label_id(svc)
        except Exception as e:
            print(f"# grok_bucho label soft-fail: {e}", file=sys.stderr)

    scope_missing = False

    def _archive(msg: dict[str, Any]) -> None:
        nonlocal archived, scope_missing
        if dry_run or _keep_inbox() or scope_missing:
            return
        try:
            if archive_processed(svc, msg, label_id):
                archived += 1
        except Exception as e:
            if is_scope_error(e):
                # 権限不足は全件同じ結果になる。1 回だけ書いて、この回の片付けは止める
                scope_missing = True
                print(
                    "# grok_bucho archive skip: トークンに gmail.modify が無い"
                    "（estate の Gmail トークンを再認可すれば片付けが動く）",
                    file=sys.stderr,
                )
                return
            print(f"# grok_bucho archive soft-fail id={msg.get('id')}: {e}", file=sys.stderr)

    relay_items: list[dict[str, Any]] = []
    fail_counts: dict[str, int] = dict(state.get("fail_counts") or {})
    notified: set[str] = set(state.get("fail_notified_ids") or [])
    total_failed = 0
    total_skipped = 0
    for msg in messages:
        mid = msg["id"]
        if mid in processed and not reprocess:
            # 以前の取込済みで受信トレイに残っているものも片付ける
            _archive(msg)
            continue
        body = msg.get("body") or ""
        cmds, placeholders = parse_mark_lines(body)
        discovery_preview = parse_discovery_yaml_from_text(body)
        entry: dict[str, Any] = {
            "message_id": mid,
            "subject": msg.get("subject"),
            "parsed_marks": len(cmds),
            "parsed_discovery": len(discovery_preview),
        }
        if placeholders:
            # ひな形のまま（{上のid} 等）の行は適用せず飛ばす。再試行は続けないが、黙って成功にもしない
            skipped = [{"id": p["raw_id"], "status": p["status"], "reason": p.get("reason") or "placeholder id"}
                       for p in placeholders]
            entry["skipped_marks"] = skipped
            entry["result"] = "partial"
            total_skipped += len(skipped)
            print(
                f"# grok_bucho skip --mark id={mid}: "
                + ", ".join(f"{s['id']}（{s['reason']}）" for s in skipped),
                file=sys.stderr,
            )
        if cmds or placeholders:
            out = apply_marks_from_text(
                body, dry_run=dry_run, default_date=mail_date_jst(msg.get("date") or ""), source="hawk"
            )
            entry["apply"] = out
            total_marks += out.get("parsed", 0)
            total_applied += out.get("applied", 0)
            total_failed += out.get("failed", 0)
            entry["ok"] = out.get("ok", False)
        else:
            entry["apply"] = {"ok": True, "skipped": "no --mark in body"}

        if discovery_preview:
            disc = merge_vendors_from_text(body, dry_run=dry_run)
            entry["discovery"] = disc
            total_discovery_parsed += disc.get("parsed", 0)
            total_discovery_added += disc.get("added", 0)
            entry["ok"] = entry.get("ok", True) and disc.get("ok", False)
        else:
            entry["discovery"] = {"ok": True, "skipped": "no discovery yaml"}

        if "ok" not in entry:
            entry["ok"] = True

        results.append(entry)
        if not dry_run:
            if entry["ok"]:
                # 全行成功したメールだけ処理済みにする（失敗行があれば次回も再取込）
                processed.add(mid)
                fail_counts.pop(mid, None)
                _archive(msg)
            else:
                fail_counts[mid] = int(fail_counts.get(mid, 0)) + 1
                entry["fail_count"] = fail_counts[mid]
                if fail_counts[mid] >= FAIL_NOTIFY_THRESHOLD and mid not in notified:
                    errs = (entry.get("apply") or {}).get("errors") or []
                    ids = ", ".join(str(e.get("id")) for e in errs[:5]) or "（探索追記）"
                    if notify_fn(
                        f"🔴 Grok部長メールの取込が{fail_counts[mid]}回続けて失敗\n"
                        f"メール {mid} · 失敗行: {ids}（台帳に無い id など）"
                    ):
                        notified.add(mid)
                        entry["ops_notified"] = True
        # 受付窓口へは成功時と初回失敗時だけ送る（失敗の再試行のたびに重ねない）
        if entry["ok"] or fail_counts.get(mid, 1) <= 1:
            relay_items.append(intake_item_from_mail(msg))

    if not dry_run and results:
        state["processed_ids"] = sorted(processed)[-500:]
        # 一覧から消えた古い失敗記録は捨てる
        seen = {m["id"] for m in messages}
        state["fail_counts"] = {k: v for k, v in fail_counts.items() if k in seen}
        state["fail_notified_ids"] = sorted(notified & seen)[-200:]
        save_state(state)
        _share_import_time(str(state.get("last_run_at") or ""))

    relay: dict[str, Any] = {"enabled": intake_relay_enabled()}
    if relay["enabled"] and not dry_run:
        relay.update(relay_to_intake(relay_items))
        if relay.get("error"):
            print(f"# grok_bucho intake relay soft-fail: {relay}", file=sys.stderr)
    elif relay["enabled"]:
        relay["would_send"] = len(relay_items)

    summary = {
        "ok": True,
        "messages_seen": len(messages),
        "messages_processed": len(results),
        "marks_parsed": total_marks,
        "marks_applied": total_applied,
        "marks_failed": total_failed,
        "marks_skipped_placeholder": total_skipped,
        "discovery_parsed": total_discovery_parsed,
        "discovery_added": total_discovery_added,
        "dry_run": dry_run,
        "archived": archived,
        "intake_relay": relay,
        "results": results,
    }

    print("📎 Grok部長メール取込")
    print(f"- 対象: 直近{days}日 · subject {BUCHO_PREFIX}")
    print(f"- 処理: {len(results)}通（一覧{len(messages)}通）")
    print(f"- --mark: 解析 {total_marks} 件 · 反映 {total_applied} 件 · 失敗 {total_failed} 件")
    if total_skipped:
        print(
            f"- --mark 飛ばした: {total_skipped} 件（id が {{上のid}} 等のひな形・"
            "折り返しを継いでも --status の値が無い行。results の skipped_marks）"
        )
    print(
        f"- 探索追記: 解析 {total_discovery_parsed} 件 · 新規追加 {total_discovery_added} 件"
    )
    print(f"- 受信トレイから整理: {archived} 通（ラベル「{BUCHO_LABEL}」・既読）")
    if dry_run:
        print("- モード: dry-run（YAML 未更新）")
    elif not results:
        print("- 新規メールなし（またはすべて処理済み）")
    print(f"BUCHO_MAIL_APPLY:{json.dumps(summary, ensure_ascii=False)}")
    return summary


def _share_import_time(last_run_at: str) -> None:
    """取込時刻を sync_meta に置く。GHA の 516 見守りが取込待ちの送信を赤にしないため（2026-12-29）。"""
    try:
        import jarvis_vendor_outreach_stall_runner as stall

        stall.remember_mark_import(last_run_at)
    except Exception as e:  # 失敗しても取込は止めない
        print(f"# grok_bucho share import time soft-fail: {e}", file=sys.stderr)


def _soft_stall_evening_after_marks(marks_applied: int) -> None:
    """S2 --mark 反映後に stall runner（sync + 日次 #report）。失敗しても本処理は止めない。"""
    if marks_applied <= 0:
        return
    if os.environ.get("JARVIS_VENDOR_OUTREACH_STALL_DISABLE", "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return
    stall = REPO / "scripts" / "jarvis_vendor_outreach_stall_runner.py"
    if not stall.is_file():
        return
    try:
        r = subprocess.run(
            [child_python(), str(stall), "--apply", "--evening", "--lane", "all"],
            cwd=str(REPO),
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=180,
        )
        if r.stdout:
            print(r.stdout.rstrip())
        if r.returncode != 0:
            print(
                f"# vendor_outreach_stall after marks soft-fail rc={r.returncode}",
                file=sys.stderr,
            )
    except Exception as e:
        print(f"# vendor_outreach_stall after marks soft-fail: {e}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="YAML に反映")
    ap.add_argument("--dry-run", action="store_true", help="プレビューのみ")
    ap.add_argument("--days", type=int, default=14, help="検索日数（既定14）")
    ap.add_argument(
        "--reprocess",
        action="store_true",
        help="処理済み message_id も再実行",
    )
    args = ap.parse_args()

    if not args.apply and not args.dry_run:
        args.dry_run = True

    out = apply_from_gmail(
        dry_run=not args.apply,
        days=args.days,
        reprocess=args.reprocess,
    )
    if args.apply and out.get("ok"):
        _soft_stall_evening_after_marks(int(out.get("marks_applied") or 0))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

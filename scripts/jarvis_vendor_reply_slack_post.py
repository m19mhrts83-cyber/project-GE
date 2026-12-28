#!/usr/bin/env python3
"""地場業者返信 triage → Slack #consult に草案＋操作ボタン。

本線（コスパ優先・2026-10-19）:
  Block Kit の action_id ボタン → 既存 consult-action（SLACK_SIGNING_SECRET）
  が block_actions を受け、アプリ内で送信／スキップ／編集モーダル。
  投稿は Bot chat.postMessage（SLACK_BOT_TOKEN）優先。無ければ Incoming Webhook。

フォールバック:
  --url-buttons … 署名付き URL ボタン（ブラウザ。Interactivity 不要）
  context に URL も常時残す

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_reply_slack_post.py --from-triage
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_reply_slack_post.py --id re-vendor-xxxx --dry-run

正本: docs/KURASHIFT_業者返信_Slack操作_20261019.md
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jarvis_action_keys import sign_link, signing_key  # noqa: E402
from lib.quality_gate import blocks_action, evaluate, observe
import jarvis_slack_captain as captain  # noqa: E402
from jarvis_vendor_mail_text import (  # noqa: E402
    clean_mail_body,
    slack_escape,
    split_for_slack,
)

REPO = Path(__file__).resolve().parents[1]

DEFAULT_CONSULT_CHANNEL = "C0C7R0UF3MM"

VR_ACTION_IDS = {
    "send": "vendor_reply_send",
    "skip": "vendor_reply_skip",
    "edit": "vendor_reply_edit",
}


def _dashboard() -> str:
    return (
        (os.environ.get("JARVIS_DASHBOARD_URL") or "").strip().rstrip("/")
        or "https://jarvis-dashboard-amber.vercel.app"
    )


def _action_secret() -> str:
    """業者返信の窓口の署名の鍵（VENDOR_REPLY_ACTION_TOKEN。移行中は PROPERTY_GATE_ACTION_TOKEN）。"""
    return signing_key("vendor")


def vr_sig(triage_id: str, action: str) -> str:
    """s= に入れる期限つきの署名（`<署名>.<期限>`）。鍵が無ければ空。"""
    return sign_link("vendor", f"vr:{triage_id}:{action}")


def vr_url(triage_id: str, action: str) -> str:
    s = vr_sig(triage_id, action)
    base = _dashboard()
    return f"{base}/api/g/vr/{action}/{triage_id}?s={s}"


def _webhook_consult() -> str:
    return (
        (os.environ.get("SLACK_WEBHOOK_AI_TEAM_CONSULT") or "").strip()
        or (os.environ.get("SLACK_WEBHOOK_AI_TEAM_REPORT") or "").strip()
    )


def _bot_token() -> str:
    return (os.environ.get("SLACK_BOT_TOKEN") or "").strip()


def _consult_channel() -> str:
    return (
        (os.environ.get("SLACK_CONSULT_CHANNEL_ID") or "").strip()
        or DEFAULT_CONSULT_CHANNEL
    )


def truncate(s: str, n: int) -> str:
    s = (s or "").replace("\r\n", "\n").strip()
    if len(s) <= n:
        return s
    return s[: n - 1] + "…"


def _button_elements(tid: str, *, url_mode: bool) -> list[dict[str, Any]]:
    send_u = vr_url(tid, "send")
    edit_u = vr_url(tid, "edit")
    skip_u = vr_url(tid, "skip")
    if url_mode:
        return [
            {"type": "button", "text": {"type": "plain_text", "text": "この草案で送信", "emoji": True}, "style": "primary", "url": send_u},
            {"type": "button", "text": {"type": "plain_text", "text": "編集して送信", "emoji": True}, "url": edit_u},
            {"type": "button", "text": {"type": "plain_text", "text": "返信なし", "emoji": True}, "url": skip_u},
        ]
    return [
        {"type": "button", "text": {"type": "plain_text", "text": "この草案で送信", "emoji": True}, "style": "primary", "action_id": VR_ACTION_IDS["send"], "value": f"vr:send:{tid}"},
        {"type": "button", "text": {"type": "plain_text", "text": "編集して送信", "emoji": True}, "action_id": VR_ACTION_IDS["edit"], "value": f"vr:edit:{tid}"},
        {"type": "button", "text": {"type": "plain_text", "text": "返信なし", "emoji": True}, "action_id": VR_ACTION_IDS["skip"], "value": f"vr:skip:{tid}"},
    ]


def purchase_move_buttons(row: dict[str, Any]) -> list[dict[str, Any]]:
    """［#物件購入 へ移す］（アイテム740）。失敗してもカードは出す。"""
    try:
        import jarvis_purchase_route as purchase

        return purchase.move_buttons(row)
    except Exception as e:  # noqa: BLE001
        print(f"# purchase button soft-fail: {type(e).__name__}", file=sys.stderr)
        return []


def inbound_blocks(original_body: str, *, tid: str) -> list[dict[str, Any]]:
    """受け取ったメールを全文で（引用・署名は省き、長文は section を分けて）出す。

    2026-12-04 松野さん: 業者開拓で届いたメールは Slack で全文表示してほしい。
    以前は 900 字で切っていた。
    """
    cleaned = clean_mail_body(original_body)
    parts, truncated = split_for_slack(slack_escape(cleaned.text or "(本文なし)"))
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": "*受け取った文面（全文）*"}}
    ]
    for part in parts:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": part}})
    notes = []
    if cleaned.folded_note():
        notes.append(cleaned.folded_note())
    if truncated:
        notes.append("長いので途中まで。続きはダッシュボード")
    if notes:
        notes.append(f"Dashboard `/mail/{tid}` に元の全文とやり取りの流れ")
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": " · ".join(notes)}]})
    return blocks


def build_payload(row: dict[str, Any], *, url_mode: bool, record_gate: bool = False) -> dict[str, Any]:
    tid = str(row.get("id") or "")
    pl = row.get("payload") or {}
    partner = str(row.get("partner") or pl.get("vendor_name") or "業者")
    subject = str(row.get("subject") or "(件名なし)")
    draft = truncate(str(row.get("draft_text") or ""), 900)
    vid = str(pl.get("vendor_id") or "")
    prop = pl.get("has_property_signal")
    prop_s = "物件シグナルあり" if prop else "質問／その他"
    received = str(row.get("received_at") or "")
    thread = pl.get("vendor_thread") if isinstance(pl.get("vendor_thread"), dict) else {}
    send_u = vr_url(tid, "send")
    edit_u = vr_url(tid, "edit")
    skip_u = vr_url(tid, "skip")
    mode_note = "アプリ内ボタン（Interactivity）" if not url_mode else "URLボタン（ブラウザ）"
    elements = _button_elements(tid, url_mode=url_mode)
    if not url_mode:
        elements += purchase_move_buttons(row)
    def is_send(button: dict[str, Any]) -> bool:
        return button.get("action_id") == VR_ACTION_IDS["send"] or button.get("url", "").partition("?")[0] == send_u.partition("?")[0]

    send_action = any(is_send(button) for button in elements)
    gate_facts = {"send_action": send_action, "has_draft": bool(str(row.get("draft_text") or "").strip())}
    gate_result = observe("516", "vendor_reply_send_card", tid, gate_facts) if record_gate \
        else evaluate("516", "vendor_reply_send_card", tid, gate_facts)
    send_blocked = blocks_action(gate_result)
    if send_blocked:
        # 空の草案は送れない。カードと編集・返信なしは残し、NG を1行で示す。
        elements = [button for button in elements if not is_send(button)]
    text = (
        f"【業者返信】{partner}\n件名: {subject}\n{prop_s}"
        + (f" · {vid}" if vid else "")
        + f"\n[{mode_note}]"
    )
    if url_mode:
        text += ("" if send_blocked else f"\n送信確認: {send_u}") + f"\n編集: {edit_u}\n返信なし確認: {skip_u}"
    head_meta = f"*件名*\n{slack_escape(subject)}\n*{prop_s}*" + (f" · `{vid}`" if vid else "")
    if received:
        head_meta += f"\n受信 {received}"
    if thread.get("my_replies") is not None:
        head_meta += f"\nこの業者への松野さんの返信 {thread.get('my_replies')} 回"
        if thread.get("folder"):
            head_meta += f"（やり取りフォルダ `{thread.get('folder')}`）"
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": f"業者返信 — {partner[:40]}", "emoji": True}},
        {"type": "section", "text": {"type": "mrkdwn", "text": head_meta}},
        *inbound_blocks(str(row.get("original_body") or ""), tid=tid),
        {"type": "divider"},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*返信草案*\n```{draft or '(草案なし)'}```"}},
        {"type": "actions", "block_id": f"vr_actions_{tid[:24]}", "elements": elements},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": (
            f"id=`{tid}` · {mode_note} · Dashboard `/mail/{tid}`"
            + (("\n確認URL: " + ("" if send_blocked else f"<{send_u}|送信確認> · ") + f"<{edit_u}|編集> · <{skip_u}|返信なし確認>") if url_mode else "")
        )}]},
    ]
    if send_blocked:
        notice = {"type": "section", "text": {"type": "mrkdwn", "text": "*品質ゲート NG*: 返信草案が空のため送信ボタンを外しました（編集して送信・返信なしは使えます）"}}
        blocks.insert(blocks.index(next(b for b in blocks if b["type"] == "actions")), notice)
    return {"text": text, "blocks": blocks, "username": "Jarvis 業者返信"}


def post_bot_message(payload: dict[str, Any], *, dry_run: bool) -> int:
    token = _bot_token()
    channel = _consult_channel()
    body = {"channel": channel, "text": payload.get("text") or "業者返信", "blocks": payload.get("blocks") or []}
    if dry_run:
        print("# dry-run chat.postMessage")
        print(json.dumps(body, ensure_ascii=False, indent=2)[:4000])
        return 0
    if not token:
        return 3
    body.update(captain.face_fields("516", token))
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        "https://slack.com/api/chat.postMessage",
        data=data,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            j = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not j.get("ok"):
                print(f"❌ chat.postMessage: {j.get('error')}", file=sys.stderr)
                return 1
            print(f"✅ Slack vendor-reply Bot OK channel={channel} ts={j.get('ts')}")
            return 0
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        print(f"❌ Slack HTTP {e.code}: {err}", file=sys.stderr)
        return 1


def post_webhook(payload: dict[str, Any], *, dry_run: bool) -> int:
    url = _webhook_consult()
    if dry_run:
        print("# dry-run Slack webhook payload")
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:4000])
        return 0
    if not url:
        print("❌ SLACK_WEBHOOK_AI_TEAM_CONSULT（or REPORT）未設定", file=sys.stderr)
        return 2
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            print(f"✅ Slack vendor-reply Webhook OK status={resp.status} body={body!r}")
            return 0
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        print(f"❌ Slack HTTP {e.code}: {err}", file=sys.stderr)
        return 1


def post_slack(payload: dict[str, Any], *, dry_run: bool, force_webhook: bool) -> int:
    if not _action_secret():
        print("⚠️ 署名の鍵が未設定（VENDOR_REPLY_ACTION_TOKEN／移行中の PROPERTY_GATE_ACTION_TOKEN。予備 URL 署名なし）", file=sys.stderr)
    use_bot = bool(_bot_token()) and not force_webhook
    if use_bot:
        rc = post_bot_message(payload, dry_run=dry_run)
        if rc == 3:
            return post_webhook(payload, dry_run=dry_run)
        return rc
    return post_webhook(payload, dry_run=dry_run)


def load_pending_from_supabase(*, limit: int) -> list[dict[str, Any]]:
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb = create_client(url, key)
    r = (
        sb.table("triage_items")
        .select(
            "id,status,subject,draft_text,original_body,from_email,partner,payload,received_at,updated_at,created_at,kind"
        )
        .eq("status", "pending")
        .order("updated_at", desc=True)
        .limit(max(limit * 5, 50))
        .execute()
    )
    import jarvis_purchase_route as purchase

    router = purchase.router(sb)  # 止めている時は None（全部ここで #consult へ）
    rows: list[dict[str, Any]] = []
    for x in r.data or []:
        pl = x.get("payload") or {}
        if not pl.get("re_vendor_reply"):
            continue
        if pl.get("slack_vr_posted_at"):
            continue
        if router and router(x) == "purchase":
            continue  # #物件購入 のスレッドだけに出す（二重に出さない・アイテム740）
        rows.append(x)
        if len(rows) >= limit:
            break
    return rows


def mark_posted(ids: list[str]) -> None:
    from datetime import datetime, timezone

    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key or not ids:
        return
    sb = create_client(url, key)
    now = datetime.now(timezone.utc).isoformat()
    for rid in ids:
        r = (
            sb.table("triage_items")
            .select("payload")
            .eq("id", rid)
            .maybe_single()
            .execute()
        )
        if r is None or not r.data:  # 行が消えていたら印を付けない（maybe_single の 0 件は None）
            continue
        pl = dict(r.data.get("payload") or {})
        pl["slack_vr_posted_at"] = now
        sb.table("triage_items").update(
            {"payload": pl, "updated_at": now}
        ).eq("id", rid).execute()


def fetch_one(tid: str) -> dict[str, Any] | None:
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    sb = create_client(url, key)
    r = (
        sb.table("triage_items")
        .select(
            "id,status,subject,draft_text,original_body,from_email,partner,payload,received_at"
        )
        .eq("id", tid)
        .maybe_single()
        .execute()
    )
    return r.data if r is not None else None  # 0 件は None（maybe_single）


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from-triage", action="store_true", help="pending の業者返信を投稿")
    ap.add_argument("--id", help="特定 triage id を1件投稿")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-mark", action="store_true", help="slack_vr_posted_at を書かない")
    ap.add_argument("--url-buttons", action="store_true", help="署名 URL ボタン（ブラウザ）。既定は action_id アプリ内")
    ap.add_argument("--webhook", action="store_true", help="Bot があっても Incoming Webhook で投稿")
    args = ap.parse_args()

    if os.environ.get("JARVIS_VENDOR_REPLY_SLACK_DISABLE", "").strip() in {"1", "true", "yes"}:
        print("disabled via JARVIS_VENDOR_REPLY_SLACK_DISABLE=1")
        return 0

    url_mode = bool(args.url_buttons)
    if (
        not url_mode
        and not _bot_token()
        and not (os.environ.get("SLACK_SIGNING_SECRET") or "").strip()
    ):
        print(
            "⚠️ SLACK_BOT_TOKEN / SLACK_SIGNING_SECRET なし → URL ボタンにフォールバック",
            file=sys.stderr,
        )
        url_mode = True

    rows: list[dict[str, Any]] = []
    if args.id:
        one = fetch_one(args.id.strip())
        if not one:
            print(f"not found: {args.id}", file=sys.stderr)
            return 2
        rows = [one]
    elif args.from_triage:
        rows = load_pending_from_supabase(limit=args.limit)
    else:
        ap.print_help()
        return 2

    print(
        f"📎 vendor reply slack — candidates={len(rows)} "
        f"mode={'url' if url_mode else 'interactive'} "
        f"via={'webhook' if args.webhook or not _bot_token() else 'bot'}"
    )
    posted: list[str] = []
    for row in rows:
        tid = str(row.get("id") or "")
        payload = build_payload(row, url_mode=url_mode, record_gate=not args.dry_run)
        rc = post_slack(payload, dry_run=args.dry_run, force_webhook=args.webhook)
        if rc != 0:
            return rc
        print(f"  - posted {tid} {row.get('partner')}")
        posted.append(tid)

    if posted and not args.dry_run and not args.no_mark:
        mark_posted(posted)
        print(f"# marked slack_vr_posted_at n={len(posted)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

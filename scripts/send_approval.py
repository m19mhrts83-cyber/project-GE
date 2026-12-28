#!/usr/bin/env python3
"""送信の承認（アイテム709）: 外へ送る物を、松野さんがページで見て「送信する」を押してから送る。

  1. create  ボットが依頼を1件作る → 承認ページの URL が出る（Slack のカードの URL ボタンに入れる）
  2. 松野さんがページで中身を読み、押す（押せるのは本人のログインだけ。DB でも守る）
  3. check   押されて未着手の物があれば exit 0、無ければ exit 1（定時の --precheck 用・AI なし）
     pending 押されて未着手の物を JSON で1行ずつ（本文なし）
  4. claim   送り始める。取れるのは1人だけ。出た中身を、そのまま送る（一字も変えない）
  5. finish  結果を残す（sent / failed / unknown）。写真は消す。unknown は自動で送り直さない
  cancel     取り消す（押された後でも、claim の前なら効く）
  show / list

例:
  python3 scripts/send_approval.py create --by 001 --item 709 --channel form --title "○○への問い合わせ" \\
    --destination "○○ お問い合わせフォーム https://…" --body-file body.txt --image screen.png

秘密は ~/git-repos/.env.jarvis_private から読む（値は出さない）。手順: docs/AIエージェントチーム/83_送信の承認ページ_20261228.md
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_action_keys import ACTION_KEY_ENV, sign_link, signing_key_name  # noqa: E402
from watch_ask_lib import dashboard_base, load_private_env  # noqa: E402

TABLE = "send_approvals"
ID_RE = re.compile(r"^sa-[0-9a-f]{16}$")
CHANNELS = ("form", "mail", "chat", "other")
RESULTS = ("sent", "failed", "unknown")
DEFAULT_HOURS = 72
MAX_HOURS = 14 * 24 - 1
MAX_IMAGES_B64 = 3_000_000  # ページ1枚に載せるため（Vercel の応答は 4.5MB まで）
SIGNATURES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))
# 一覧・知らせに出してよい列（本文・宛先・写真は出さない）
BRIEF = "id,item,requested_by,channel,title,state,created_at,expires_at,pressed_at"


class SendApprovalError(Exception):
    """利用者に見せてよい短い理由。"""


def page_url(aid: str, exp: datetime, *, now: float | None = None, env: Mapping[str, str] | None = None) -> str:
    """署名つきの URL。リンクの期限＝依頼の期限。専用の鍵が無ければ空文字。

    本番の Vercel は ACTION_KEYS_STRICT=1 で、物件ゲートの鍵の署名を受けない。予備の鍵で開けない URL を出さない。
    """
    if signing_key_name("send", env) != ACTION_KEY_ENV["send"]:
        return ""
    start = datetime.now(timezone.utc).timestamp() if now is None else now
    token = sign_link("send", f"sa:{aid}:open", start, env, ttl_sec=exp.timestamp() - start)
    return f"{dashboard_base(env)}/send-approval/{aid}?s={token}" if token else ""


def load_image(spec: str) -> dict[str, str]:
    """`path` か `path::説明`。"""
    raw_path, _, caption = spec.partition("::")
    path = Path(raw_path).expanduser()
    if not path.is_file():
        raise SendApprovalError(f"写真が見つかりません: {path}")
    data = path.read_bytes()
    mime = next((m for sig, m in SIGNATURES if data.startswith(sig)), "")
    if not mime and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "image/webp"
    if not mime:
        raise SendApprovalError(f"写真は PNG・JPEG・WebP だけです: {path}")
    return {"mime": mime, "b64": base64.b64encode(data).decode("ascii"), "caption": caption.strip()[:200]}


def build_row(
    *,
    by: str,
    channel: str,
    title: str,
    destination: str,
    body: str,
    item: str = "",
    images: list[dict[str, str]] | None = None,
    attention: str = "",
    thread_url: str = "",
    hours: float = DEFAULT_HOURS,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not body.strip():
        raise SendApprovalError("送る内容（本文）が空です。全文がそろってから作ってください")
    if not (by.strip() and title.strip() and destination.strip()):
        raise SendApprovalError("依頼したボット・題・宛先は空にできません")
    if channel not in CHANNELS:
        raise SendApprovalError("送り方が正しくありません")
    if not 0 < hours <= MAX_HOURS:
        raise SendApprovalError(f"期限は {MAX_HOURS} 時間までです")
    images = images or []
    if sum(len(i["b64"]) for i in images) > MAX_IMAGES_B64:
        raise SendApprovalError("写真が大きすぎます（合わせて約2.2MBまで）。縮めて作り直してください")
    exp = (now or datetime.now(timezone.utc)) + timedelta(hours=hours)
    return {
        "id": "sa-" + secrets.token_hex(8),
        "item": item.strip() or None,
        "requested_by": by.strip(),
        "channel": channel,
        "title": title.strip(),
        "destination": destination.strip(),
        "body": body,
        "images": images,
        "attention": attention.strip() or None,
        "thread_url": thread_url.strip() or None,
        "expires_at": exp.isoformat(timespec="seconds"),
    }


class Store:
    """send_approvals を service_role で読み書きする（押すことはできない。DB が断る）。"""

    def __init__(self, env: Mapping[str, str] | None = None, opener: Any = None) -> None:
        e = os.environ if env is None else env
        self.url = (e.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
        self.key = (e.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not self.url or not self.key:
            raise SendApprovalError("Supabase の設定がありません（.env.jarvis_private）")
        self.opener = opener or urllib.request.urlopen

    def _req(self, method: str, params: dict[str, str], body: Any = None) -> list[dict[str, Any]]:
        req = urllib.request.Request(
            f"{self.url}/rest/v1/{TABLE}?{urllib.parse.urlencode(params)}",
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={
                "apikey": self.key,
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "Prefer": "return=representation",
            },
            method=method,
        )
        try:
            with self.opener(req, timeout=30) as resp:
                return list(json.loads(resp.read().decode("utf-8") or "[]"))
        except urllib.error.HTTPError as e:
            try:
                msg = str(json.loads(e.read().decode("utf-8")).get("message") or "")[:200]
            except (ValueError, OSError, AttributeError):
                msg = ""
            raise SendApprovalError(f"Supabase が断りました（{e.code}）{msg}") from None
        except (urllib.error.URLError, OSError) as e:
            raise SendApprovalError(f"Supabase に届きませんでした（{type(e).__name__}）") from None

    def insert(self, row: dict[str, Any]) -> None:
        self._req("POST", {"select": "id"}, row)

    def get(self, aid: str, cols: str = "*") -> dict[str, Any]:
        rows = self._req("GET", {"select": cols, "id": f"eq.{check_id(aid)}"})
        if not rows:
            raise SendApprovalError("この依頼は見つかりません")
        return rows[0]

    def list(self, states: tuple[str, ...], cols: str = BRIEF) -> list[dict[str, Any]]:
        return self._req("GET", {"select": cols, "state": f"in.({','.join(states)})", "order": "created_at.asc", "limit": "200"})

    def move(self, aid: str, frm: tuple[str, ...], fields: dict[str, Any], cols: str = BRIEF) -> dict[str, Any] | None:
        """frm の状態の時だけ書き換える。取れなければ None（先に誰かが進めた）。"""
        rows = self._req("PATCH", {"select": cols, "id": f"eq.{check_id(aid)}", "state": f"in.({','.join(frm)})"}, fields)
        return rows[0] if rows else None

    def expire_waiting(self, now_iso: str) -> int:
        return len(self._req("PATCH", {"select": "id", "state": "eq.waiting", "expires_at": f"lte.{now_iso}"}, {"state": "expired", "images": []}))


def check_id(aid: str) -> str:
    if not ID_RE.match(aid):
        raise SendApprovalError("依頼の ID の形が正しくありません（sa- で始まる19文字）")
    return aid


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def claim(store: Any, aid: str, by: str) -> dict[str, Any]:
    row = store.move(aid, ("pressed",), {"state": "sending", "claimed_by": by, "claimed_at": utc_now()}, "*")
    if row is None:
        state = store.get(aid, BRIEF)["state"]
        raise SendApprovalError(f"送り始められません（今の状態: {state}）。押された物を1人だけが取れます")
    return row


def finish(store: Any, aid: str, result: str, note: str) -> dict[str, Any]:
    if result not in RESULTS:
        raise SendApprovalError("結果は sent / failed / unknown のどれかです")
    frm = ("sending",) if result == "unknown" else ("sending", "unknown")
    row = store.move(aid, frm, {"state": result, "result_note": note[:500] or None, "finished_at": utc_now(), "images": []})
    if row is None:
        raise SendApprovalError(f"結果を残せません（今の状態: {store.get(aid, BRIEF)['state']}）。先に claim が要ります")
    return row


def cancel(store: Any, aid: str, reason: str) -> dict[str, Any]:
    row = store.move(aid, ("waiting", "pressed"), {"state": "cancelled", "result_note": reason[:500] or None, "finished_at": utc_now(), "images": []})
    if row is None:
        raise SendApprovalError(f"取り消せません（今の状態: {store.get(aid, BRIEF)['state']}）")
    return row


def out(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="送信の承認（アイテム709）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="依頼を作り、承認ページの URL を出す")
    c.add_argument("--by", required=True, help="依頼したボット（番号か名前）")
    c.add_argument("--item", default="", help="Orca のアイテム番号")
    c.add_argument("--channel", required=True, choices=CHANNELS)
    c.add_argument("--title", required=True)
    c.add_argument("--destination", required=True, help="どこへ（宛先の名前とアドレス・URL）")
    c.add_argument("--body-file", required=True, help="送る中身の全文（- で標準入力）")
    c.add_argument("--image", action="append", default=[], help="画面の写真。path か path::説明（繰り返し可）")
    c.add_argument("--attention", default="", help="要点・注意（送る内容には入らない）")
    c.add_argument("--thread-url", default="")
    c.add_argument("--hours", type=float, default=DEFAULT_HOURS, help=f"期限（既定 {DEFAULT_HOURS} 時間）")
    sub.add_parser("check", help="押されて未着手があれば exit 0、無ければ 1、読めなければ 2")
    sub.add_parser("pending", help="押されて未着手の物（本文なし）")
    sub.add_parser("list", help="終わっていない物（本文なし）")
    for name, extra in (("show", ()), ("claim", ("by",)), ("finish", ("result", "note")), ("cancel", ("reason",))):
        p = sub.add_parser(name)
        p.add_argument("id")
        for x in extra:
            p.add_argument(f"--{x}", required=x != "note", default="" if x == "note" else None, choices=RESULTS if x == "result" else None)
    return ap


def main(argv: list[str] | None = None, *, store: Any = None) -> int:
    a = parser().parse_args(argv)
    load_private_env()
    try:
        store = store or Store()
        if a.cmd == "create":
            body = sys.stdin.read() if a.body_file == "-" else Path(a.body_file).expanduser().read_text(encoding="utf-8")
            row = build_row(
                by=a.by, item=a.item, channel=a.channel, title=a.title, destination=a.destination, body=body,
                images=[load_image(s) for s in a.image], attention=a.attention, thread_url=a.thread_url, hours=a.hours,
            )
            url = page_url(row["id"], datetime.fromisoformat(row["expires_at"]))
            if not url:
                raise SendApprovalError("署名の鍵がありません（SEND_APPROVAL_ACTION_TOKEN）。依頼は作っていません")
            store.insert(row)
            out({"id": row["id"], "url": url, "expires_at": row["expires_at"]})
        elif a.cmd in ("check", "pending"):
            store.expire_waiting(utc_now())
            rows = store.list(("pressed",))
            if a.cmd == "check":
                return 0 if rows else 1
            for r in rows:
                out(r)
        elif a.cmd == "list":
            for r in store.list(("waiting", "pressed", "sending", "unknown")):
                out(r)
        elif a.cmd == "show":
            r = store.get(a.id)
            r["images"] = len(r.get("images") or [])
            out(r)
        elif a.cmd == "claim":
            r = claim(store, a.id, a.by)
            r["images"] = len(r.get("images") or [])
            out(r)
        elif a.cmd == "finish":
            out(finish(store, a.id, a.result, a.note))
        elif a.cmd == "cancel":
            out(cancel(store, a.id, a.reason))
    except (SendApprovalError, OSError, UnicodeDecodeError) as e:
        print(f"send_approval: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

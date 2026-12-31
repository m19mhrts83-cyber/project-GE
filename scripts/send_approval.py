#!/usr/bin/env python3
"""送信の承認（アイテム709）: 外へ送る物を、松野さんがページで見て「送信する」を押してから送る。

  1. create  ボットが依頼を1件作る → 承認ページの URL が出る（Slack のカードの URL ボタンに入れる）
  2. 松野さんがページで中身を読み、押す（押せるのは本人のログインだけ。DB でも守る）
  3. check   押されて未着手の物があれば exit 0、無ければ exit 1（定時の --precheck 用・AI なし）
     pending 押されて未着手の物を JSON で1行ずつ（本文なし）
  4. メール  send    取る → 中身の印を確かめる → Gmail で送る → 送信済みを読み戻す → 結果を残す（1回だけ）
             verify  unknown の時に、送信済みを探して決着させる（送り直さない）
     ほか    claim   送り始める。取れるのは1人だけ。出た中身を、そのまま送る（一字も変えない）
             finish  結果を残す（sent / failed / unknown）。写真は消す。unknown は自動で送り直さない
  cancel     取り消す（押された後でも、送り始める前なら効く）
  show / list

メールは、同じ案件で作り直すたびに次の版になり、前の版は押せなくなる（アイテム835）。
例:
  python3 scripts/send_approval.py create --by 001 --item 835 --reply-triage <デスクの行の id> --body-file body.txt --card-file card.json
  python3 scripts/send_approval.py create --by 001 --item 835 --revise <前の版の ID> --body-file body2.txt --card-file card.json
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
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
import send_approval_mail as sam  # noqa: E402
from jarvis_action_keys import ACTION_KEY_ENV, sign_link, signing_key_name  # noqa: E402
from watch_ask_lib import dashboard_base, load_private_env  # noqa: E402

TABLE = "send_approvals"
ID_RE = re.compile(r"^sa-[0-9a-f]{16}$")
DIRECT_RE = re.compile(r"^sd-[0-9a-f]{16}$")  # 承認ページを通らない送信（send_rights の holder）
CHANNELS = ("form", "mail", "chat", "other")
RESULTS = ("sent", "failed", "unknown")
DEFAULT_HOURS = 72
MAX_HOURS = 14 * 24 - 1
MAX_IMAGES_B64 = 3_000_000  # ページ1枚に載せるため（Vercel の応答は 4.5MB まで）
SIGNATURES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))
# 一覧・知らせに出してよい列（本文・宛先・写真は出さない）
BRIEF = "id,item,requested_by,channel,title,version,state,created_at,expires_at,pressed_at"
WAKE = BRIEF + ",thread_url,result_note,trial:mail->trial"
STUCK_MIN = 10  # メールが sending のままこれだけたったら、途中で落ちたとみなす
SEND_WITHIN = 30  # 最後の確かめから、送る要求を出すまでの秒数の上限
STUCK_NOTE = "途中で止まりました。送れたか確かめられていません"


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
    case_key: str = "",
    mail: dict[str, Any] | None = None,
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
        **({"case_key": case_key} if case_key else {}),
        **({"mail": mail} if mail else {}),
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

    def _req(self, method: str, params: dict[str, str], body: Any = None, table: str = TABLE) -> Any:
        req = urllib.request.Request(
            f"{self.url}/rest/v1/{table}?{urllib.parse.urlencode(params)}",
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
                got = json.loads(resp.read().decode("utf-8") or "[]")
                return got if table.startswith("rpc/") else list(got)
        except urllib.error.HTTPError as e:
            try:
                msg = str(json.loads(e.read().decode("utf-8")).get("message") or "")[:200]
            except (ValueError, OSError, AttributeError):
                msg = ""
            if "may still be running" in msg:
                raise SendApprovalError("まだ戻せません。送る処理が残っているかもしれないので、見回りが unknown にしてから30分待ってください") from None
            raise SendApprovalError(f"Supabase が断りました（{e.code}）{msg}") from None
        except (urllib.error.URLError, OSError) as e:
            raise SendApprovalError(f"Supabase に届きませんでした（{type(e).__name__}）") from None

    def insert(self, row: dict[str, Any]) -> dict[str, Any]:
        rows = self._req("POST", {"select": "id,version,supersedes,content_hash"}, row)
        return rows[0] if rows else {}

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

    def case(self, case_key: str) -> list[dict[str, Any]]:
        """同じ案件の版を、新しい順に。"""
        return self._req("GET", {"select": "id,version,state,created_at,item,thread_url,mail", "case_key": f"eq.{case_key}", "order": "version.desc"})

    def triage(self, tid: str) -> dict[str, Any] | None:
        cols = "id,status,kind,channel,account,gmail_message_id,payload"
        rows = self._req("GET", {"select": cols, "id": f"eq.{tid}"}, table="triage_items")
        return rows[0] if rows else None

    def set_draft(self, tid: str, body: str) -> bool:
        """デスクの下書きを、作った版と同じ文にそろえる（送信済みの行は触らない）。"""
        q = {"select": "id", "id": f"eq.{tid}", "status": "neq.sent"}
        return bool(self._req("PATCH", q, {"draft_text": body, "updated_at": utc_now()}, "triage_items"))

    def stop_stuck(self, before_iso: str) -> int:
        """送っている途中で落ちたメールを unknown にする。"""
        q = {"select": "id", "state": "eq.sending", "mail": "not.is.null", "claimed_at": f"lt.{before_iso}"}
        return len(self._req("PATCH", q, {"state": "unknown", "result_note": STUCK_NOTE, "finished_at": utc_now()}))

    def recent_stuck(self, after_iso: str) -> list[dict[str, Any]]:
        return self._req("GET", {"select": WAKE, "state": "eq.unknown", "result_note": f"eq.{STUCK_NOTE}", "finished_at": f"gt.{after_iso}"})

    # 送る権利（send_rights）。承認ページを通らない送信の分だけを扱う。書くのは DB の関数だけ
    def right(self, holder: str) -> dict[str, Any]:
        rows = self._req("GET", {"select": "*", "holder": f"eq.{holder}"}, table="send_rights")
        if not rows:
            raise SendApprovalError("この送信は見つかりません")
        return rows[0]

    def _rpc(self, name: str, body: dict[str, Any]) -> Any:
        return self._req("POST", {}, body, f"rpc/{name}")

    def resolve_right(self, holder: str, state: str, evidence: dict[str, Any] | None, note: str) -> None:
        if self._rpc("send_right_resolve", {"p_holder": holder, "p_state": state, "p_evidence": evidence, "p_note": note}) is not True:
            raise SendApprovalError("結果を残せません（決着させられるのは unknown の物だけです）")

    def open_direct(self, after_iso: str = "") -> list[dict[str, Any]]:
        """途中で落ちた分を unknown にしてから、不明のままの物を返す。"""
        self._rpc("send_right_stop_stuck", {})
        q = {"select": "id:holder,state,via,account,triage_id,note,finished_at", "holder": "like.sd-*", "state": "eq.unknown", "order": "finished_at.asc"}
        return self._req("GET", {**q, **({"finished_at": f"gt.{after_iso}"} if after_iso else {})}, table="send_rights")

    def finish_claimed(self, aid: str, mark: str, state: str, note: str, evidence: dict[str, Any] | None) -> bool:
        body = {"p_id": check_id(aid), "p_claim": mark, "p_state": state, "p_note": note or None, "p_evidence": evidence}
        return self._rpc("send_approval_finish", body) is True

    def expire_waiting(self, now_iso: str) -> int:
        return len(self._req("PATCH", {"select": "id", "state": "eq.waiting", "expires_at": f"lte.{now_iso}"}, {"state": "expired", "images": []}))


def check_id(aid: str) -> str:
    if not ID_RE.match(aid):
        raise SendApprovalError("依頼の ID の形が正しくありません（sa- で始まる19文字）")
    return aid


def utc_now(minutes: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def claim(store: Any, aid: str, by: str) -> dict[str, Any]:
    # 自分だけの印。メールは、この印を渡した処理だけが結果を残せる（DB が見る）
    mark = f"{by}#{secrets.token_hex(8)}"
    row = store.move(aid, ("pressed",), {"state": "sending", "claimed_by": mark, "claimed_at": utc_now()}, "*")
    if row is None:
        state = store.get(aid, BRIEF)["state"]
        raise SendApprovalError(f"送り始められません（今の状態: {state}）。押された物を1人だけが取れます")
    return row


def finish(store: Any, aid: str, result: str, note: str, evidence: dict[str, Any] | None = None, mark: str = "") -> dict[str, Any]:
    """結果を残す。mark は、送る処理が自分で取った印。印なしでは、送っている途中のメールは閉じられない。"""
    if result not in RESULTS:
        raise SendApprovalError("結果は sent / failed / unknown のどれかです")
    if mark:
        if not store.finish_claimed(aid, mark, result, note[:500], evidence):
            raise SendApprovalError(f"結果を残せません（今の状態: {store.get(aid, BRIEF)['state']}）")
        return store.get(aid)
    frm = ("sending",) if result == "unknown" else ("sending", "unknown")
    fields = {"state": result, "result_note": note[:500] or None, "finished_at": utc_now(), "images": []}
    if evidence:
        fields["evidence"] = evidence
    row = store.move(aid, frm, fields)
    if row is None:
        raise SendApprovalError(f"結果を残せません（今の状態: {store.get(aid, BRIEF)['state']}）。先に claim が要ります")
    return row


def cancel(store: Any, aid: str, reason: str) -> dict[str, Any]:
    row = store.move(aid, ("waiting", "pressed"), {"state": "cancelled", "result_note": reason[:500] or None, "finished_at": utc_now(), "images": []})
    if row is None:
        raise SendApprovalError(f"取り消せません（今の状態: {store.get(aid, BRIEF)['state']}）")
    return row


# ---------------------------------------------------------------- メール（アイテム835）


def build_mail(store: Any, a: Any, box_of: sam.Boxes) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """引数 → (案件の鍵, 機械欄, 知らせること)。前の版があれば、指定の無い欄は引き継ぐ。"""
    triage_id = None
    parts: dict[str, Any] = {"to": [], "subject": "", "in_reply_to": None, "references": [], "thread_id": None}
    account = a.from_account
    last: dict[str, Any] | None = None

    if a.revise:
        prev = store.get(a.revise)
        if not (prev.get("mail") and prev.get("case_key")):
            raise SendApprovalError("この依頼には版がありません。新しく作ってください")
        case_key = prev["case_key"]
        last = store.case(case_key)[0]
        if last["id"] != a.revise:
            raise SendApprovalError(f"もう新しい版（v{last['version']}・{last['id']}）があります。中身を見てから、そちらを直してください")
        parts, triage_id = dict(prev["mail"]), prev["mail"]["triage_id"]
        account = account or parts["from_account"]
    elif a.reply_triage or a.reply_message:
        mailbox, ref = a.mailbox, a.reply_message
        if a.reply_triage:
            t = store.triage(a.reply_triage)
            if not t:
                raise SendApprovalError("デスクの行が見つかりません")
            payload = t.get("payload") or {}
            if t["status"] == "sent":
                raise SendApprovalError("デスクではもう送信済みです")
            if t.get("kind") != "mail" or "chatwork" in str(t.get("channel") or "").lower() or payload.get("inquiry_reminder"):
                raise SendApprovalError("この行は、送信の承認のメールとしては扱えません")
            if not t.get("gmail_message_id"):
                raise SendApprovalError("デスクの行に Gmail の id がありません。--reply-message と --mailbox で元のメールを指定してください")
            triage_id, ref = t["id"], t["gmail_message_id"]
            names = {"livingsupport": "admin", "mail_estate": "estate", "mail_m19m": "m19m"}
            received = str(t.get("account") or "admin").lower()  # 届いた宛先の箱
            mailbox = str(payload.get("mailbox_account") or received).lower()  # 元のメールが今ある箱（m19m 宛は admin へ転送）
            received, mailbox = names.get(received, received), names.get(mailbox, mailbox)
        if mailbox not in sam.TOKENS:
            raise SendApprovalError("元のメールがある受信箱（--mailbox estate / admin / m19m）が要ります")
        if not a.reply_triage:
            received = mailbox
        original = sam.find_original(box_of(mailbox), ref)
        last = next(iter(store.case(sam.case_key_of(original))), None)
        # 差出人を先に決める: 指定 → 前の版と同じ → 試しは estate → 届いた箱。スレッドは、その箱の物だけを使う
        account = account or ((last or {}).get("mail") or {}).get("from_account") or ("estate" if a.trial else received)
        if account not in sam.TOKENS:
            raise SendApprovalError("届いた箱から返せません。--from-account で差出人を指定してください")
        parts = sam.reply_parts(original, box_of(account), mailbox == account)
        case_key = parts.pop("case_key")
    else:
        case_key, account = sam.new_case_key(), account or "estate"

    old = (last or {}).get("mail") or {}
    if last:
        a.item, a.thread_url = a.item or last.get("item") or "", a.thread_url or last.get("thread_url") or ""
    if last and not a.revise and old:
        # 別の経路で直した宛先・件名を、黙って元に戻さない
        parts["to"], parts["subject"] = old["to"], old["subject"]
        triage_id = triage_id or old["triage_id"]
    if a.revise and account != old["from_account"]:
        parts["thread_id"] = None
        if parts["in_reply_to"]:
            ids = box_of(account).search(f"rfc822msgid:{parts['in_reply_to'].strip('<>')}")
            parts["thread_id"] = box_of(account).headers(ids[0])["threadId"] if len(ids) == 1 else None

    sender = box_of(account).address()
    trial = bool(a.trial or old.get("trial"))
    to = sam.addresses(a.to) or ([box_of("m19m").address()] if trial else parts["to"])
    if not to:
        raise SendApprovalError("宛先が決まりません。--to で指定してください")
    if not trial and to == [sender]:
        raise SendApprovalError("宛先が差出人と同じです。--to で指定してください")
    cc = [] if a.no_cc or trial else sam.addresses(a.cc) or list(old.get("cc") or [])
    attachments = [] if a.no_attach else [sam.attachment_entry(x) for x in a.attach] or list(old.get("attachments") or [])
    mail = {
        "from_account": account, "from": sender, "to": to, "cc": cc,
        "bcc": [] if trial else sam.with_archive_bcc(sender, to, cc, sam.addresses(a.bcc) or list(old.get("bcc") or [])),
        "subject": a.subject.strip() or parts["subject"], "in_reply_to": parts["in_reply_to"], "references": parts["references"],
        "thread_id": parts["thread_id"], "triage_id": triage_id, "trial": trial, "attachments": attachments,
    }
    sam.check_mail(mail, lambda: box_of("m19m").address())
    info = {"from": sender, "to": to, "cc": cc, "bcc": mail["bcc"], "subject": mail["subject"], "attachments": [x["name"] for x in attachments]}
    return case_key, mail, info


def card(row: Mapping[str, Any], url: str, version: int) -> dict[str, Any]:
    item = f"・アイテム{row['item']}" if row.get("item") else ""
    mail = row.get("mail") or {}
    dest = ", ".join(mail["to"]) if mail else row["destination"]
    return {
        "title": f"{'【試し】' if mail.get('trial') else ''}【{row['requested_by']}{item}】送ってよいですか：{row['title']}",
        "subtitle": f"宛先：{dest}" + (f"（v{version}）" if mail else ""),
        "blocks": [
            {"type": "links", "links": [{"label": "送信画面を開く", "url": url}]},
            {"type": "text", "text": "開いただけでは送りません。直す時・送らない時は、このスレッドにコメントしてください", "muted": True},
        ],
    }


def close_desk(row: Mapping[str, Any], opener: Any = None) -> str:
    """デスクの行を送信済みにする（ダッシュボードが台帳の sent を確かめてから片付ける）。結果の短い文。"""
    tid = (row.get("mail") or {}).get("triage_id")
    if not tid:
        return ""
    token = sign_link("mail", f"ma:{tid}:lwdraft", ttl_sec=600)
    if not token:
        return "デスクの片付けは未確認です（署名の鍵がありません）"
    req = urllib.request.Request(
        f"{dashboard_base()}/api/g/lwdraft/{urllib.parse.quote(tid, safe='')}",
        data=json.dumps({"s": token, "op": "approval_sent", "approval": row["id"]}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with (opener or urllib.request.urlopen)(req, timeout=60) as r:
            ok = bool(json.loads(r.read()).get("ok"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return f"デスクの片付けは未確認です（{type(e).__name__}）"
    return "デスクも送信済みにしました" if ok else "デスクの片付けは未確認です"


class TrialStop(BaseException):
    """試しで、送信の途中に止める。"""


def settle(store: Any, row: Mapping[str, Any], box: sam.Mailbox, gid: str, why: str, *, sleep: Callable[[float], None], mark: str = "") -> dict[str, Any]:
    """送る要求を出した後。送信済みを読み戻して sent か unknown に決める。"""
    ev: dict[str, Any] | None = {"gmail_message_id": gid, "account": box.account, "verified": False, "via": "send_approval"} if gid else None
    try:
        gid = gid or sam.find_sent(box, row["id"], sam.parse_ts(row["claimed_at"]), tries=3, sleep=sleep)
        if gid:
            for i in range(3):
                try:
                    ev, diff = sam.read_back(box, row, gid)
                    break
                except sam.MailUnreadable:
                    if i == 2:
                        raise
                    sleep(3)
            if not diff:
                return finish(store, row["id"], "sent", "送信済みを読み戻して確かめました", ev, mark)
            why = f"送信済みの中身が版と違います（{diff}）"
        else:
            why = f"{why}。送信済みにも見つかりません"
    except sam.MailUnreadable as e:
        why = f"{why or '送信済みを読み戻せません'}（{e}）"
    if row["state"] == "unknown":
        raise SendApprovalError(f"まだ決着していません: {why}")
    return finish(store, row["id"], "unknown", why, ev, mark)


def send(store: Any, aid: str, by: str, box_of: sam.Boxes, *, trial_stop: str = "", sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    row = store.get(aid)
    mail = row.get("mail")
    if not mail:
        raise SendApprovalError("この依頼には機械欄がありません。claim で受け取って送ってください")
    if row["state"] != "pressed":
        raise SendApprovalError(f"送れません（今の状態: {row['state']}）。押された物だけを1回送れます")
    if trial_stop and not mail["trial"]:
        raise SendApprovalError("途中で止める試しは、試しの依頼でだけできます")

    # 1. 取る前に、読むだけの確かめ。読めない時は押された状態のまま終わる（見回りがもう一度やる）
    stop, files = "", []
    other: dict[str, Any] | None = None  # 別の経路で出ていた返信
    box = box_of(mail["from_account"])
    try:
        # 別の経路の返信を最初に見る。後の理由で止まると、返信が出ているのに権利を戻してしまうため
        first = sam.parse_ts(store.case(row["case_key"])[-1]["created_at"])
        other = sam.sent_elsewhere(row, first, box_of)
        desk = store.triage(mail["triage_id"]) if mail["triage_id"] else {"status": ""}
        if desk and desk["status"] == "sent" and (other or {}).get("elsewhere") != "sent":
            p = desk.get("payload") or {}
            gid = str((p.get("send_evidence") or {}).get("gmail_message_id") or p.get("gmail_sent_id") or "")
            other = {"elsewhere": "sent" if gid else "maybe", "account": p.get("gmail_sent_account"), "other_gmail_message_id": gid or None}
            raise sam.MailStop("デスクではもう送信済みです" + ("" if gid else "（送ったメールの id は残っていません）"))
        if other:
            sure = other["elsewhere"] == "sent"
            raise sam.MailStop(f"同じ返信が別の経路で{'もう出ています' if sure else '出ているようです'}（{other['account']} の送信済み）")
        if not desk:
            raise sam.MailStop("デスクの行が見つかりません")
        if box.address() != mail["from"]:
            raise sam.MailStop("差出人のアカウントが、承認された物と違います")
        sam.check_mail(mail, lambda: box_of("m19m").address())
        files = sam.load_attachments(mail["attachments"])
    except sam.MailUnreadable as e:
        raise SendApprovalError(f"確かめられないので送っていません（押された状態のままです）: {e}") from None
    except sam.MailStop as e:
        stop = str(e)

    # 2. 取る（1人だけ）。DB も、押された印と中身が同じかを見る
    try:
        row = claim(store, aid, by)
    except SendApprovalError as e:
        if "case is sent" in str(e):
            cancel(store, aid, "別の画面から、もう返信を送っているため止めました。送っていません")
            raise SendApprovalError("別の画面から、もう返信を送っているため止めました。送っていません") from None
        if "case is" in str(e):
            raise SendApprovalError("別の画面からの返信が、送っている途中か不明です。決着するまで送りません（押された状態のままです）") from None
        if "differs from what was pressed" not in str(e):
            raise
        cancel(store, aid, "中身が、押された版と違うため止めました。送っていません")
        raise SendApprovalError("中身が、押された版と違うため止めました。送っていません") from None

    asked, mark = False, row["claimed_by"]
    try:
        if not stop and sam.content_hash(row) != row["pressed_hash"]:
            stop = "中身の印が、押された版と違います"
        if stop and other and other["elsewhere"] == "maybe":
            # 推定だけでは、権利を戻すことも送信済みにすることもしない。人が決めるまで両方の経路を止める
            return finish(store, aid, "unknown", f"この版は送っていません。確認待ちです：{stop}", other, mark)
        if stop:
            return finish(store, aid, "failed", f"送っていません：{stop}", other, mark)
        raw = sam.build_mime(row, files)
        diff = sam.mismatch(row, raw)  # 送った後の読み戻しと同じ物差しで、送る前にも見る
        if diff:
            return finish(store, aid, "failed", f"送っていません：組み立てたメールが版と違います（{diff}）", None, mark)
        if trial_stop == "before":
            raise TrialStop("送る直前で止めました")
        gid, why = "", ""
        # Mac が眠っていた間などに、見回りが unknown にしていたら送らない。
        # この確かめの後で眠った時のため、確かめ始めてから SEND_WITHIN 秒を過ぎたら送る所で止まる
        start = time.time()
        now = store.get(aid)
        if (now["state"], now["claimed_by"]) != ("sending", mark):
            raise SendApprovalError(f"送る直前に状態が変わっていたため、送っていません（今の状態: {now['state']}）")
        asked = True
        try:
            gid = str(box.send(raw, mail["thread_id"], start + SEND_WITHIN)["id"])
        except sam.SendLate as e:
            return finish(store, aid, "unknown", str(e), None, mark)
        except (sam.SendRejected, sam.MailUnreadable) as e:
            return finish(store, aid, "failed", f"送っていません：{e}", None, mark)
        except sam.SendUncertain as e:
            why = str(e)
        if trial_stop == "after":
            raise TrialStop("送った直後に止めました")
        return settle(store, row, box, gid, why, sleep=sleep, mark=mark)
    except SendApprovalError:
        raise  # 台帳に書けない。sending のまま残り、見回りが unknown にする
    except BaseException as e:
        # 途中で落ちた時は、送り直さずに unknown で止める
        finish(store, aid, "unknown", f"途中で止まりました（{type(e).__name__}・{'送る要求の後' if asked else '送る要求の前'}）", None, mark)
        if isinstance(e, (TrialStop, Exception)):
            return store.get(aid)
        raise


def verify_direct(store: Any, holder: str, box_of: sam.Boxes) -> dict[str, Any]:
    """承認ページを通らない送信（デスクの「送信する」など）の不明を、送信済みを探して決着させる。送らない。"""
    r = store.right(holder)
    if r["state"] != "unknown":
        raise SendApprovalError(f"unknown の物だけが対象です（今の状態: {r['state']}）")
    box = box_of({"mail_estate": "estate", "mail_m19m": "m19m"}.get(r["account"], r["account"]))
    gid = sam.find_sent(box, holder, sam.parse_ts(r["taken_at"]))
    if not gid:
        raise SendApprovalError("まだ決着していません: 送信済みに見つかりません")
    x = box.headers(gid)
    store.resolve_right(holder, "sent", {
        "gmail_message_id": gid, "gmail_thread_id": x["threadId"], "account": box.account, "to": sam.addresses([x["h"].get("to", "")]),
        "message_id": x["h"].get("message-id", ""), "sent_at": x["at"], "verified": True, "via": r["via"],
    }, "送信済みを探して確かめました")
    return {"id": holder, "state": "sent", "gmail_message_id": gid, "account": box.account, "triage_id": r["triage_id"],
            "desk": "デスクの行はまだ送信済みになっていません。デスクで回答済みにしてください"}


def verify(store: Any, aid: str, box_of: sam.Boxes, *, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    row = store.get(aid)
    if not row.get("mail") or row["state"] != "unknown":
        raise SendApprovalError(f"unknown のメールだけが対象です（今の状態: {row['state']}）")
    gid = str((row.get("evidence") or {}).get("gmail_message_id") or "")
    return settle(store, row, box_of(row["mail"]["from_account"]), gid, "", sleep=sleep)


def out(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="送信の承認（アイテム709）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="依頼を作り、承認ページの URL を出す")
    c.add_argument("--by", required=True, help="依頼したボット（番号か名前）")
    c.add_argument("--item", default="", help="Orca のアイテム番号")
    c.add_argument("--channel", default="", choices=("", *CHANNELS))
    c.add_argument("--title", default="", help="承認ページの題（メールは省くと件名）")
    c.add_argument("--destination", default="", help="どこへ（宛先の名前とアドレス・URL）。メールは --to から入る")
    c.add_argument("--body-file", required=True, help="送る中身の全文（- で標準入力）")
    c.add_argument("--image", action="append", default=[], help="画面の写真。path か path::説明（繰り返し可）")
    c.add_argument("--attention", default="", help="要点・注意（送る内容には入らない）")
    c.add_argument("--thread-url", default="")
    c.add_argument("--hours", type=float, default=DEFAULT_HOURS, help=f"期限（既定 {DEFAULT_HOURS} 時間）")
    c.add_argument("--card-file", default="", help="Slack のカードの JSON を書く先")
    m = c.add_argument_group("メール（どれかを付けると、版と機械欄のあるメールになる）")
    which = m.add_mutually_exclusive_group()
    which.add_argument("--reply-triage", default="", metavar="ID", help="デスクの行への返信")
    which.add_argument("--reply-message", default="", metavar="ID", help="元のメール（Gmail の id か Message-ID）への返信。--mailbox も要る")
    which.add_argument("--revise", default="", metavar="ID", help="この版を直した次の版。指定しない欄は引き継ぐ")
    m.add_argument("--mailbox", default="", choices=("", *sam.TOKENS), help="元のメールがある受信箱")
    m.add_argument("--from-account", default="", choices=("", *sam.TOKENS), help="差出人。省くと、返信は届いた箱、直しは前の版と同じ、新しいメールは estate")
    m.add_argument("--to", action="append", default=[])
    m.add_argument("--cc", action="append", default=[])
    m.add_argument("--no-cc", action="store_true", help="前の版の Cc を引き継がない")
    m.add_argument("--bcc", action="append", default=[], help="控え（業務の控え先）は自動で入る")
    m.add_argument("--subject", default="")
    m.add_argument("--attach", action="append", default=[], help="drive:<id> か手元のファイル（繰り返し可）")
    m.add_argument("--no-attach", action="store_true", help="前の版の添付を引き継がない")
    m.add_argument("--trial", action="store_true", help="試し。estate から m19m の自分のアドレスへだけ送れる")
    sub.add_parser("check", help="押されて未着手があれば exit 0、無ければ 1、読めなければ 2")
    sub.add_parser("pending", help="押されて未着手の物（本文なし）")
    sub.add_parser("list", help="終わっていない物（本文なし）")
    p = sub.add_parser("send", help="メールを送る（取る・印の照合・送信・読み戻し・結果まで1回で）")
    p.add_argument("id")
    p.add_argument("--by", required=True)
    p.add_argument("--trial-stop", default="", choices=("", "before", "after"), help="試しの依頼だけ: 送る直前・直後で止める")
    p = sub.add_parser("verify", help="unknown のメールを、送信済みを探して決着させる（送り直さない）")
    p.add_argument("id")
    for name, extra in (("show", ()), ("claim", ("by",)), ("finish", ("result", "note")), ("cancel", ("reason",))):
        p = sub.add_parser(name)
        p.add_argument("id")
        for x in extra:
            p.add_argument(f"--{x}", required=x != "note", default="" if x == "note" else None, choices=RESULTS if x == "result" else None)
        if name == "finish":
            p.add_argument("--already-replied", action="store_true", help="確認待ちのメールを、人が「別の経路で返信済み」と確かめた時に failed と一緒に付ける。どの道からも送れないままになる")
    return ap


def is_mail_args(a: Any) -> bool:
    return bool(a.reply_triage or a.reply_message or a.revise or a.to)


def report(row: Mapping[str, Any], full: Mapping[str, Any]) -> int:
    """send・verify の結果。sent 0／failed 1／unknown 3。"""
    desk = close_desk(full) if row["state"] == "sent" else ""
    ev = full.get("evidence") or {}
    out({
        "id": row["id"], "version": full.get("version"), "state": row["state"], "note": full.get("result_note"), "desk": desk,
        "gmail_message_id": ev.get("gmail_message_id"), "gmail_thread_id": ev.get("gmail_thread_id"), "account": ev.get("account"),
        "thread_url": full.get("thread_url"),
    })
    return {"sent": 0, "failed": 1}.get(row["state"], 3)


def main(argv: list[str] | None = None, *, store: Any = None, box_of: sam.Boxes | None = None) -> int:
    a = parser().parse_args(argv)
    load_private_env()
    try:
        store = store or Store()
        box_of = box_of or sam.boxes()
        if a.cmd == "create":
            body = sys.stdin.read() if a.body_file == "-" else Path(a.body_file).expanduser().read_text(encoding="utf-8")
            case_key, mail, info = "", None, {}
            if is_mail_args(a):
                if a.channel not in ("", "mail"):
                    raise SendApprovalError("メールの指定と --channel が合いません")
                a.channel = "mail"
                case_key, mail, info = build_mail(store, a, box_of)
            elif a.channel == "mail":
                raise SendApprovalError("メールは --reply-triage・--reply-message・--revise・--to のどれかで作ってください（宛先を機械の欄で持つため）")
            row = build_row(
                by=a.by, item=a.item, channel=a.channel, title=a.title or (mail or {}).get("subject", ""),
                destination=", ".join(mail["to"]) if mail else a.destination, body=body,
                images=[load_image(s) for s in a.image], attention=a.attention, thread_url=a.thread_url, hours=a.hours,
                case_key=case_key, mail=mail,
            )
            url = page_url(row["id"], datetime.fromisoformat(row["expires_at"]))
            if not url:
                raise SendApprovalError("署名の鍵がありません（SEND_APPROVAL_ACTION_TOKEN）。依頼は作っていません")
            made = store.insert(row) or {}
            version = int(made.get("version") or 1)
            if a.card_file:
                Path(a.card_file).expanduser().write_text(json.dumps(card(row, url, version), ensure_ascii=False), encoding="utf-8")
            res = {"id": row["id"], "url": url, "expires_at": row["expires_at"]}
            if mail:
                res.update(version=version, supersedes=made.get("supersedes"), content_hash=made.get("content_hash"), **info)
                if mail["triage_id"]:
                    try:
                        res["desk_draft"] = "そろえました" if store.set_draft(mail["triage_id"], body) else "そろえていません"
                    except SendApprovalError as e:
                        res["desk_draft"] = f"そろえていません（{e}）"
            out(res)
        elif a.cmd in ("check", "pending"):
            store.expire_waiting(utc_now())
            store.stop_stuck(utc_now(-STUCK_MIN))
            rows = store.list(("pressed",), WAKE) + store.recent_stuck(utc_now(-2 * STUCK_MIN)) + store.open_direct(utc_now(-2 * STUCK_MIN))
            if a.cmd == "check":
                return 0 if rows else 1
            for r in rows:
                is_mail = r.pop("trial", None) is not None
                r["next"] = "verify" if r["state"] == "unknown" else "send" if is_mail else "claim"
                out(r)
        elif a.cmd == "send":
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
            r = send(store, a.id, a.by, box_of, trial_stop=a.trial_stop)
            return report(r, store.get(a.id))
        elif a.cmd == "verify" and DIRECT_RE.match(a.id):
            out(verify_direct(store, a.id, box_of))
        elif a.cmd == "verify":
            return report(verify(store, a.id, box_of), store.get(a.id))
        elif a.cmd == "list":
            for r in store.list(("waiting", "pressed", "sending", "unknown")) + store.open_direct():
                out(r)
        elif a.cmd == "show":
            r = store.get(a.id)
            r["images"] = len(r.get("images") or [])
            out(r)
        elif a.cmd == "claim":
            if store.get(a.id).get("mail"):
                raise SendApprovalError("メールは send で送ってください（取る所から結果まで1回で通します）")
            r = claim(store, a.id, a.by)
            r["images"] = len(r.get("images") or [])
            out(r)
        elif a.cmd == "finish" and DIRECT_RE.match(a.id):
            if a.already_replied:
                raise SendApprovalError("直接の送信（sd-）に --already-replied は使えません。何も変えていません（不明のままなら、どの道からも送れません）")
            if a.result != "failed":
                raise SendApprovalError("直接の送信（sd-）は、verify で決めるか、送信済みに無いと人が確かめた時だけ --result failed にします")
            store.resolve_right(a.id, "released", None, a.note)
            out({"id": a.id, "state": "released"})
        elif a.cmd == "finish":
            ev = None
            r = store.get(a.id)
            if r.get("mail"):
                if a.result != "failed":
                    raise SendApprovalError("メールの sent は、verify で送信済みを読み戻して決めます。unknown は、送る処理と見回りが付けます")
                if r["state"] != "unknown":
                    raise SendApprovalError(f"手で failed にできるのは unknown のメールだけです（今の状態: {r['state']}）")
                ev = {**(r.get("evidence") or {}), "elsewhere": "sent", "confirmed": "human"} if a.already_replied else None
            elif a.already_replied:
                raise SendApprovalError("--already-replied はメールだけに使えます")
            out(finish(store, a.id, a.result, a.note, ev))
        elif a.cmd == "cancel":
            out(cancel(store, a.id, a.reason))
    except (SendApprovalError, sam.MailStop, sam.MailUnreadable, OSError, UnicodeDecodeError) as e:
        print(f"send_approval: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

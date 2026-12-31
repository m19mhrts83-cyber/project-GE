"""送信の承認のメール部分（アイテム835）: 機械欄を作る・中身の印・Gmail で送る・送信済みを読み戻す。

send_approval.py から使う。標準ライブラリだけ（定時は /usr/bin/python3 で動くため）。
token は Mac の本体 checkout の物を読むだけで、書き換えない。値は出さない。
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email import message_from_bytes, policy
from email.encoders import encode_base64
from email.header import Header
from email.message import EmailMessage
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import getaddresses
from pathlib import Path
from typing import Any, Callable, Mapping

from jarvis_cloud_gmail_send import blocked_recipients, reply_subject
from jarvis_mail_archive import apply_archive_bcc

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/"
DRIVE = "https://www.googleapis.com/drive/v3/files/"
MARK = "X-Send-Approval"  # 送ったメールに、版の id を入れる見出し
MAX_SCAN = 500
TOKENS = {"estate": "token_estate.json", "admin": "token_livingsupport.json", "m19m": "token_m19m.json"}
DRIVE_TOKEN = "token_drive_admin.json"
MAX_ATTACH = 18 * 1024 * 1024  # Gmail の上限 25MB から、符号化で増える分を引く
ADDR_RE = re.compile(r"^[^\s@<>,;\"]+@[^\s@<>,;\"]+\.[^\s@<>,;\"]+$")


class MailStop(Exception):
    """送らないと決めた理由（利用者に見せてよい短い文）。Gmail へ送る要求は出していない。"""


class MailUnreadable(Exception):
    """確かめに必要な読み取りができなかった。送らないが、もう一度やれば進むことがある。"""


class SendRejected(Exception):
    """Gmail が送信を断った（届いていない）。"""


class SendLate(Exception):
    """最後の確かめから時間がたちすぎた。送る要求は出していない。"""


class SendUncertain(Exception):
    """送る要求は出したが、送れたか分からない。"""


# ---------------------------------------------------------------- 中身の印


def _fld(k: str, v: Any) -> bytes:
    if v is None:
        return f"{k}=-\n".encode()
    raw = str(v).encode("utf-8")
    return f"{k}={len(raw)}:".encode() + raw + b"\n"


def content_hash(row: Mapping[str, Any]) -> str:
    """DB の public.send_approval_hash と同じ並び（20270110_send_approvals_versions.sql）。"""
    out = b"send-approval/1\n"
    for k in ("id", "case_key", "version", "channel", "title", "destination", "body"):
        out += _fld(k, row.get(k))
    m = row.get("mail")
    if m is not None:
        out += _fld("from_account", m["from_account"]) + _fld("from", m["from"])
        for k in ("to", "cc", "bcc", "references"):
            for v in m[k]:
                out += _fld(k, v)
        for k in ("subject", "in_reply_to", "thread_id", "triage_id"):
            out += _fld(k, m[k])
        out += _fld("trial", "true" if m["trial"] else "false")
        for a in m["attachments"]:
            for k in ("name", "mime", "size", "sha256", "source", "ref"):
                out += _fld(f"att.{k}", a[k])
    return hashlib.sha256(out).hexdigest()


# ---------------------------------------------------------------- Google（読む・送る）


def _token_file(name: str) -> Path:
    env = (os.environ.get("GMAIL_MANUAL_DIR") or "").strip()
    d = Path(env) if env else Path.home() / "git-repos" / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
    return d / name


class Google:
    """1つの token で Google の API を呼ぶ。失敗は urllib の例外のまま上げる。"""

    def __init__(self, token_name: str, opener: Any = None) -> None:
        self.path = _token_file(token_name)
        self.opener = opener or urllib.request.urlopen
        self.access = ""

    def _auth(self) -> str:
        if not self.access:
            try:
                t = json.loads(self.path.read_text(encoding="utf-8"))
                form = {k: t[k] for k in ("client_id", "client_secret", "refresh_token")}
            except (OSError, ValueError, KeyError):
                raise MailUnreadable(f"{self.path.name} を読めません") from None
            data = urllib.parse.urlencode({**form, "grant_type": "refresh_token"}).encode()
            try:
                with self.opener(urllib.request.Request("https://oauth2.googleapis.com/token", data=data), timeout=30) as r:
                    self.access = str(json.loads(r.read())["access_token"])
            except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
                raise MailUnreadable(f"{self.path.name} でログインできません（{type(e).__name__}）") from None
        return self.access

    def call(self, url: str, body: Any = None, timeout: int = 60) -> bytes:
        req = urllib.request.Request(
            url,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self._auth()}", "Content-Type": "application/json"},
            method="GET" if body is None else "POST",
        )
        with self.opener(req, timeout=timeout) as r:
            return r.read()

    def read(self, url: str, params: Mapping[str, Any] | None = None) -> bytes:
        q = f"?{urllib.parse.urlencode(params, doseq=True)}" if params else ""
        try:
            return self.call(url + q)
        except (urllib.error.URLError, OSError) as e:
            code = getattr(e, "code", "")
            raise MailUnreadable(f"Google から読めませんでした（{type(e).__name__} {code}）".replace(" ）", "）")) from None


class Mailbox:
    def __init__(self, account: str, google: Google | None = None) -> None:
        self.account = account
        self.g = google or Google(TOKENS[account])
        self._address = ""

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        return json.loads(self.g.read(GMAIL + path, params))

    def address(self) -> str:
        if not self._address:
            self._address = str(self.get("profile").get("emailAddress") or "").lower()
        if not self._address:
            raise MailUnreadable(f"{self.account} のアドレスを確かめられません")
        return self._address

    def headers(self, gmail_id: str) -> dict[str, Any]:
        m = self.get(
            f"messages/{urllib.parse.quote(gmail_id, safe='')}", format="metadata",
            metadataHeaders=["Message-ID", "References", "In-Reply-To", "Subject", "From", "Reply-To", "To", "Cc", MARK],
        )
        h: dict[str, str] = {}
        for x in (m.get("payload") or {}).get("headers") or []:
            h.setdefault(str(x.get("name") or "").lower(), str(x.get("value") or ""))
        return {"id": m.get("id"), "threadId": m.get("threadId"), "labels": m.get("labelIds") or [], "at": int(m.get("internalDate") or 0), "h": h}

    def search(self, q: str) -> list[str]:
        """全部のページをたどる。多すぎてたどり切れない時は、途中までの結果を返さずに止める。"""
        out: list[str] = []
        page: dict[str, Any] = {}
        while True:
            r = self.get("messages", q=q, maxResults=100, **page)
            out += [str(m["id"]) for m in r.get("messages") or []]
            more = r.get("nextPageToken")
            if len(out) > MAX_SCAN or (more and len(out) == MAX_SCAN):
                raise MailUnreadable(f"{self.account} の送信済みが多く、全部は確かめられません（{MAX_SCAN}通まで）")
            if not more:
                return out
            page = {"pageToken": more}

    def raw(self, gmail_id: str) -> tuple[dict[str, Any], bytes]:
        m = self.get(f"messages/{urllib.parse.quote(gmail_id, safe='')}", format="raw")
        return m, base64.urlsafe_b64decode(m["raw"] + "=" * (-len(m["raw"]) % 4))

    def send(self, raw: bytes, thread_id: str | None, before: float) -> dict[str, Any]:
        """before（壁の時計）を過ぎていたら送らない。最後の確かめの後で Mac が眠っていた時のため。"""
        body: dict[str, Any] = {"raw": base64.urlsafe_b64encode(raw).decode()}
        if thread_id:
            body["threadId"] = thread_id
        self.g._auth()  # ここで落ちるのは、送る要求を出す前
        if time.time() > before:
            raise SendLate("最後の確かめから時間がたっていたため、送っていません")
        try:
            sent = json.loads(self.g.call(GMAIL + "messages/send", body, timeout=120))
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500 and e.code != 408:
                raise SendRejected(f"Gmail が断りました（{e.code}）") from None
            raise SendUncertain(f"Gmail の返事が {e.code} でした") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise SendUncertain(f"Gmail の返事を受け取れませんでした（{type(e).__name__}）") from None
        if not sent.get("id"):
            raise SendUncertain("Gmail の返事に id がありませんでした")
        return sent


Boxes = Callable[[str], Mailbox]


def boxes() -> Boxes:
    cache: dict[str, Mailbox] = {}
    return lambda account: cache.setdefault(account, Mailbox(account))


# ---------------------------------------------------------------- 添付


def fetch_attachment(source: str, ref: str, drive: Google | None = None) -> tuple[str, str, bytes]:
    """(名前, 種類, 中身)。Google ドキュメント等の、そのまま送れない物は断る。"""
    if source == "file":
        p = Path(ref).expanduser()
        if not p.is_file():
            raise MailStop(f"添付が見つかりません: {p.name}")
        return p.name, mimetypes.guess_type(p.name)[0] or "application/octet-stream", p.read_bytes()
    g = drive or Google(DRIVE_TOKEN)
    url = DRIVE + urllib.parse.quote(ref, safe="")
    meta = json.loads(g.read(url, {"fields": "name,mimeType,size,trashed", "supportsAllDrives": "true"}))
    if meta.get("trashed"):
        raise MailStop(f"添付がゴミ箱にあります: {meta.get('name')}")
    if str(meta.get("mimeType", "")).startswith("application/vnd.google-apps"):
        raise MailStop(f"Google の書類はそのまま添付できません。PDF などに書き出してください: {meta.get('name')}")
    return str(meta["name"]), str(meta["mimeType"]), g.read(url, {"alt": "media", "supportsAllDrives": "true"})


def attachment_entry(spec: str, drive: Google | None = None) -> dict[str, Any]:
    """`drive:<id>` か、手元のファイルの path。"""
    source, ref = ("drive", spec[6:].strip()) if spec.startswith("drive:") else ("file", str(Path(spec).expanduser().resolve()))
    name, mime, data = fetch_attachment(source, ref, drive)
    return {"name": name, "mime": mime.split(";")[0].strip(), "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "source": source, "ref": ref}


def load_attachments(entries: list[dict[str, Any]], drive: Google | None = None) -> list[tuple[dict[str, Any], bytes]]:
    out = []
    for a in entries:
        _, _, data = fetch_attachment(a["source"], a["ref"], drive)
        if len(data) != a["size"] or hashlib.sha256(data).hexdigest() != a["sha256"]:
            raise MailStop(f"添付の中身が、承認された物と違います: {a['name']}")
        out.append((a, data))
    return out


# ---------------------------------------------------------------- 機械欄を作る


def addresses(values: list[str]) -> list[str]:
    out: list[str] = []
    for _, a in getaddresses(values):
        a = a.strip().lower()
        if a and a not in out:
            out.append(a)
    return out


def find_original(box: Mailbox, ref: str) -> dict[str, Any]:
    """返信先の元メール。ref は Gmail の id か Message-ID。"""
    ref = ref.strip()
    if "@" in ref:
        ids = box.search(f"rfc822msgid:{ref.strip('<>')}")
        if len(ids) != 1:
            raise MailStop(f"元のメールを1通に決められません（{box.account} に {len(ids)} 通）")
        ref = ids[0]
    o = box.headers(ref)
    if not re.match(r"^<[^<>\s]+>$", o["h"].get("message-id", "").strip()):
        raise MailStop("元のメールに Message-ID がありません")
    return o


def case_key_of(o: Mapping[str, Any]) -> str:
    return f"mid:{o['h']['message-id'].strip()}"


def reply_parts(o: Mapping[str, Any], sender: Mailbox, same_box: bool) -> dict[str, Any]:
    """元のメール → 案件の鍵・返信先の欄。thread は、差出人の箱に同じメールがある時だけ付ける。"""
    h = o["h"]
    mid = h["message-id"].strip()
    refs = [r for r in re.findall(r"<[^<>\s]+>", h.get("references") or h.get("in-reply-to") or "") if r != mid]
    thread = o["threadId"] if same_box else None
    if not same_box:
        ids = sender.search(f"rfc822msgid:{mid.strip('<>')}")
        thread = sender.headers(ids[0])["threadId"] if len(ids) == 1 else None
    return {
        "case_key": case_key_of(o),
        "to": addresses([h.get("reply-to") or h.get("from") or ""])[:1],
        "subject": reply_subject(" ".join(h.get("subject", "").split())),
        "in_reply_to": mid,
        "references": [*refs, mid],
        "thread_id": thread or None,
    }


def with_archive_bcc(sender: str, to: list[str], cc: list[str], bcc: list[str]) -> list[str]:
    """業務メールの控え（アイテム732 の決まり）を Bcc に入れる。estate だけ。"""
    if sender != "matsuno.estate@gmail.com":  # public-ok: 本人の業務用アドレス（gmail_archive_bcc.py と同じ）
        return bcc
    msg = EmailMessage()
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if bcc:
        msg["Bcc"] = ", ".join(bcc)
    apply_archive_bcc(msg, sender)
    return addresses([str(v) for v in msg.get_all("Bcc", [])])


def check_mail(m: Mapping[str, Any], own_m19m: Callable[[], str]) -> None:
    """作る時と送る直前の両方で通す検査（形は DB も見る）。"""
    everyone = [*m["to"], *m["cc"], *m["bcc"]]
    for a in everyone:
        if not ADDR_RE.match(a):
            raise MailStop(f"宛先の形が正しくありません: {a}")
    bad = blocked_recipients(", ".join(everyone))
    if bad:
        raise MailStop(f"送ってはいけない宛先です（noreply・自動通知）: {bad[0]}")
    if sum(a["size"] for a in m["attachments"]) > MAX_ATTACH:
        raise MailStop("添付が大きすぎます（合わせて 18MB まで）")
    if m["trial"] and (m["from_account"] != "estate" or everyone != [own_m19m()]):
        raise MailStop("試しは estate から m19m の自分のアドレスへだけ送れます（Cc・Bcc なし）")


# ---------------------------------------------------------------- 組み立てる・確かめる


def build_mime(row: Mapping[str, Any], files: list[tuple[dict[str, Any], bytes]]) -> bytes:
    m = row["mail"]
    body = MIMEText(row["body"], "plain", "utf-8")
    msg: Any = body
    if files:
        msg = MIMEMultipart("mixed")
        msg.attach(body)
        for a, data in files:
            main, _, sub = a["mime"].partition("/")
            part = MIMEBase(main, sub)
            part.set_payload(data)
            encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", a["name"]))
            msg.attach(part)
    msg["From"] = m["from"]
    msg["To"] = ", ".join(m["to"])
    if m["cc"]:
        msg["Cc"] = ", ".join(m["cc"])
    if m["bcc"]:
        msg["Bcc"] = ", ".join(m["bcc"])
    msg[MARK] = row["id"]
    msg["Subject"] = m["subject"] if m["subject"].isascii() else Header(m["subject"], "utf-8")
    if m["in_reply_to"]:
        msg["In-Reply-To"] = m["in_reply_to"]
        msg["References"] = " ".join(m["references"] or [m["in_reply_to"]])
    return msg.as_bytes()


def _text(s: str) -> str:
    return s.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def mismatch(row: Mapping[str, Any], raw: bytes) -> str:
    """送信済みの中身が版と違う所。同じなら空。"""
    m = row["mail"]
    msg = message_from_bytes(raw, policy=policy.default)
    if str(msg.get(MARK) or "").strip() != row["id"]:
        return "版の印の見出し"
    for name, ja in (("from", "差出人"), ("to", "宛先"), ("cc", "Cc"), ("bcc", "Bcc")):
        want = [m["from"]] if name == "from" else m[name]
        if sorted(addresses([str(v) for v in msg.get_all(name, [])])) != sorted(want):
            return ja
    if " ".join(str(msg.get("subject") or "").split()) != " ".join(m["subject"].split()):
        return "件名"
    if "".join(str(msg.get("in-reply-to") or "").split()) != (m["in_reply_to"] or ""):
        return "返信先"
    part = msg.get_body(preferencelist=("plain",))
    if part is None or _text(part.get_content()) != _text(row["body"]):
        return "本文"
    got = sorted((p.get_filename() or "", p.get_content_type(), hashlib.sha256(p.get_payload(decode=True) or b"").hexdigest()) for p in msg.iter_attachments())
    if got != sorted((a["name"], a["mime"].lower(), a["sha256"]) for a in m["attachments"]):
        return "添付"
    return ""


def read_back(box: Mailbox, row: Mapping[str, Any], gmail_id: str) -> tuple[dict[str, Any], str]:
    """(証拠, 違う所)。送信済みを同じスレッドから読む。"""
    meta, raw = box.raw(gmail_id)
    thread = box.get(f"threads/{urllib.parse.quote(str(meta['threadId']), safe='')}", format="minimal")
    in_thread = any(x.get("id") == meta["id"] and "SENT" in (x.get("labelIds") or []) for x in thread.get("messages") or [])
    diff = mismatch(row, raw) if in_thread else "送信済みの印"
    if not diff and row["mail"]["thread_id"] and meta["threadId"] != row["mail"]["thread_id"]:
        diff = "スレッド"
    msg = message_from_bytes(raw, policy=policy.default)
    return {
        "gmail_message_id": meta["id"], "gmail_thread_id": meta["threadId"], "account": box.account,
        "from": row["mail"]["from"], "to": row["mail"]["to"], "message_id": str(msg.get("message-id") or ""),
        "sent_at": int(meta.get("internalDate") or 0), "verified": not diff, "via": "send_approval",
    }, diff


def sent_elsewhere(row: Mapping[str, Any], since: datetime, box_of: Boxes) -> dict[str, Any] | None:
    """この案件の最初の版より後に、別の経路で出た返信。無ければ None。

    elsewhere が sent なら、返信先の見出しが元のメールを指す確かな物。maybe は、References・スレッド・件名と相手からの推定。

    3つの箱の、その間の送信済みを全部見る。全部は見られない時は MailUnreadable（送らない）。
    """
    m = row["mail"]
    irt = m["in_reply_to"]
    subject = " ".join(m["subject"].split()).lower()
    people = {*m["to"], *m["cc"]}
    start = int(since.timestamp()) - 60
    maybe: dict[str, Any] | None = None
    for account in TOKENS:
        box = box_of(account)
        threads = {box.headers(x)["threadId"] for x in box.search(f"rfc822msgid:{irt.strip('<>')}")} if irt else set()
        for gid in box.search(f"in:sent after:{start}"):
            x = box.headers(gid)
            h = x["h"]
            if "SENT" not in x["labels"] or x["at"] < start * 1000 or (irt and h.get("message-id", "").strip() == irt):
                continue
            header = h.get("in-reply-to", "")
            if irt and header.split() == [irt]:
                return {"elsewhere": "sent", "account": account, "other_gmail_message_id": gid}  # 件名や宛先を変えていても、同じメールへの返信
            # コメント付きや、id が空白なしで並ぶ形もある。元の id が少しでも入っていれば、別のメールとは決めない
            mixed = bool(irt) and irt in "".join(header.split())
            if not mixed and re.search(r"<[^<>]+>", header):
                continue  # 別のメールへの返信
            # 返信先の見出しが無い物（デスクの直接の送信など）は、スレッドか、件名と相手で見る。
            # References は前のメールも全部含む。そこに元のメールがあっても、別のメールへの返信かもしれない
            listed = bool(irt) and irt in "".join(h.get("references", "").split())
            same = " ".join(h.get("subject", "").split()).lower() == subject and people & set(addresses([h.get("to", ""), h.get("cc", "")]))
            if mixed or listed or x["threadId"] in threads or same:
                maybe = maybe or {"elsewhere": "maybe", "account": account, "other_gmail_message_id": gid}
    return maybe


def find_sent(box: Mailbox, mark: str, since: datetime, *, tries: int = 1, wait: float = 5, sleep: Callable[[float], None] = time.sleep) -> str:
    """送れたか分からない時に、送信済みから、この1回で送った物を探す。無ければ空。

    版（か直接の送信）の id を X-Send-Approval の見出しに入れて送り、送信済みでも残ることを実物で確かめた（2026-12-31）。
    同じ文の別のメールには付いていないので、取り違えない。時刻は探す範囲を絞るためだけに使う。
    """
    for i in range(tries):
        if i:
            sleep(wait)
        for gid in box.search(f"in:sent after:{int(since.timestamp()) - 60}"):
            x = box.headers(gid)
            if "SENT" in x["labels"] and x["h"].get(MARK.lower(), "").strip() == mark:
                return gid
    return ""


def parse_ts(s: str) -> datetime:
    """DB の時刻。小数の桁は末尾の 0 が落ちて届く（3.9 の fromisoformat は 3・6 桁しか読めない）。"""
    return datetime.fromisoformat(re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), s.replace("Z", "+00:00")))


def new_case_key() -> str:
    return f"new:{secrets.token_hex(8)}"

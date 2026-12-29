#!/usr/bin/env python3
"""業者開拓のやり取りを、自分が数回返したら OneDrive のやり取りフォルダへ残す。

何をする物か:
  業者からの返信（Supabase の triage_items）と、もうフォルダのある業者について、estate の Gmail から送受信を読み、
  パートナー相談フォルダの V_<業者名>/5.やり取り.md に新しい順で書く。メールは読むだけで、送信はしない。AI は呼ばない。
  正本: 516_業者開拓フォロー係/flow.md「業者返信の全文表示とやり取りフォルダ」

使い方（token のあるリポの直下で。PyYAML・Google API・supabase の入った Python を使う）:
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_vendor_thread_folder.py --check                      # 設定の確認だけ
  "$PY" scripts/jarvis_vendor_thread_folder.py                              # 予定を見るだけ（dry-run）
  "$PY" scripts/jarvis_vendor_thread_folder.py --apply                      # ★本当に書く
  "$PY" scripts/jarvis_vendor_thread_folder.py --apply --email <業者アドレス>  # ★1社だけ
  ほかに --min-replies（フォルダを作る返信数）・--days（業者返信を何日さかのぼるか。既定 90）

書き込みの有無:
  --check             通信も書き込みもしない
  引数なし／--dry-run  Supabase と Gmail を読んで予定を出すだけ（--apply と一緒でも --dry-run が勝つ）
  --apply             ★5.やり取り.md を作る・追記する（消さない）。triage_items.payload.vendor_thread
                      （my_replies / folder / threshold / synced_at）を書く。Slack カードとダッシュボードが読む

設定（値はリポに書かない。環境変数 → .env.jarvis_private の順。名前の一覧は config/personal.example.env）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY  必須
  YORITOORI_BASE_PATH       パートナー相談フォルダ（任意。無ければ JARVIS_ONEDRIVE_ROOT の下、それも無ければホームの OneDrive の下）
  KURASHIFT_MAIL_TOKEN_DIR  token_estate.json の置き場（任意。既定 このリポの 215 のマニュアルフォルダ）
  GMAIL_ESTATE_EMAIL        estate のアドレス（任意）。入れてあれば、token が別のアカウントの物の時に止まる
  JARVIS_VENDOR_THREAD_MIN_REPLIES  しきい値（任意）。--min-replies → これ →
                            config/kurashift_re_vendor_reply_template.yaml の thread_folder_min_replies → 3 の順
  鍵・token の値は表示しない。標準出力には業者名が出るので、公開の場所に貼らない。

画面（ブラウザ）:
  使わない。Gmail・Supabase の API とファイルだけなので、画面なし・画面ロック中でも動く。OneDrive の同期フォルダが
  見えていることが要る（Mac の外では、置き場を YORITOORI_BASE_PATH で渡す）。
  token が無い・切れている時は、同意の画面を開かずに止まる。token の再認可だけは、本人の画面での同意が要る。

終了コード:
  0 最後まで動いた／1 設定・token・置き場が無い、読めない・書けない業者があった、--check で不足あり／2 引数の誤り

決めたこと（2026-12-04。変えるならここと flow.md）:
  - 返信数 = その業者から最初にメールが届いた後に、estate からその業者へ送ったメールの数。最初の問合せは数えない。
    Slack の「この草案で送信」も Gmail 送信なので数に入る。
  - 「V_」で始め、パートナー名簿（P 番号）には足さない（足すと業者返信カードが #consult に出なくなるため）。
  - 書き方は既存の 5.やり取り.md と同じ（見出し `### 日時｜相手名｜相手から返信/自分から送信｜要約`、
    新しい順、`---` 区切り）。各見出しの下に `<!-- gmail:<id> -->` を入れて二重追記を防ぐ。
  - フォルダができた業者は、以後は件数に関係なく新しいメールを追記する。

呼び出し元: jarvis_kurashift_vendor_reply_triage.py --push（失敗しても取込は続く）
テスト: scripts/tests/test_jarvis_vendor_thread_folder.py（ネット・本物の token なし）・test_vendor_reply_fulltext_thread.py
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses, parseaddr
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import yaml

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_personal_config import personal_value  # noqa: E402
from jarvis_vendor_mail_text import clean_mail_body, html_to_text  # noqa: E402

PARTNER_BASE_REL = "215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
TOKEN_NAME = "token_estate.json"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]
PARTNER_BASE_ENV = "YORITOORI_BASE_PATH"
ONEDRIVE_ROOT_ENV = "JARVIS_ONEDRIVE_ROOT"
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
ACCOUNT_ENV = "GMAIL_ESTATE_EMAIL"
MIN_REPLIES_ENV = "JARVIS_VENDOR_THREAD_MIN_REPLIES"
SUPABASE_ENVS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
YORITOORI_FILENAME = "5.やり取り.md"
TIMELINE_HEADING = "## やり取り（時系列）"
FOLDER_PREFIX = "V_"
TEMPLATE_PATH = REPO / "config" / "kurashift_re_vendor_reply_template.yaml"
DEFAULT_MIN_REPLIES = 3
GMAIL_ID_RE = re.compile(r"<!--\s*gmail:([0-9a-zA-Z]+)\s*-->")
META_RE = re.compile(r"<!--\s*(vendor_email|vendor_id):\s*([^\s>]+)\s*-->")
# 複数の会社が同じアドレスで送る自動配信（アットホームの noreplyto@ など）。アドレスで集めると
# 他社のメールが混ざるので対象外。apps/jarvis-dashboard/lib/vendorThread.ts の SHARED_SENDER_RE と同じ。
SHARED_SENDER_RE = re.compile(r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply)[^@]*@", re.I)


class SetupError(Exception):
    """設定・token・置き場が原因で進めない。文面に秘密の値を入れない。"""


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def path_setting(name: str) -> Path | None:
    raw = setting(name)
    return Path(os.path.expandvars(raw)).expanduser() if raw else None


def error_label(exc: Exception) -> str:
    """例外の種類と HTTP の番号だけ（本文には接続先やアドレスが混ざる）。"""
    if isinstance(exc, SetupError):
        return str(exc)
    status = getattr(getattr(exc, "resp", None), "status", None)
    return type(exc).__name__ + (f" {status}" if status else "")


# ---------------------------------------------------------------- 純粋関数（テスト対象）


@dataclass
class ThreadMessage:
    msg_id: str
    at: datetime
    direction: str  # inbound | outbound
    subject: str
    body: str
    from_addr: str = ""


@dataclass
class VendorTarget:
    email: str
    name: str
    vendor_id: str = ""
    triage_ids: list[str] = field(default_factory=list)


def min_replies_setting(cli: int | None = None) -> int:
    if cli and cli > 0:
        return cli
    env = setting(MIN_REPLIES_ENV)
    if env.isdigit() and int(env) > 0:
        return int(env)
    try:
        data = yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8")) or {}
        v = int(((data.get("settings") or {}).get("thread_folder_min_replies")) or 0)
        if v > 0:
            return v
    except (OSError, ValueError, TypeError):
        pass
    return DEFAULT_MIN_REPLIES


def count_my_replies(msgs: Iterable[ThreadMessage]) -> int:
    """業者から最初に届いた後の、自分（estate）からの送信数。"""
    ordered = sorted(msgs, key=lambda m: m.at)
    first_in = next((m.at for m in ordered if m.direction == "inbound"), None)
    if first_in is None:
        return 0
    return sum(1 for m in ordered if m.direction == "outbound" and m.at > first_in)


def safe_folder_name(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", (name or "").strip())
    s = re.sub(r"\s+", "", s)[:40] or "業者"
    return f"{FOLDER_PREFIX}{s}"


def make_summary(body: str, max_len: int = 50) -> str:
    text = re.sub(r"\s+", " ", (body or "").strip())
    for prefix in (r"^\S{1,20}\s*様\s*", r"^お世話になっております[.。]?\s*", r"^お世話になります[.。]?\s*"):
        text = re.sub(prefix, "", text).strip()
    if not text:
        return "（本文なし）"
    return text if len(text) <= max_len else text[:max_len].rstrip() + "…"


def format_block(m: ThreadMessage, vendor_name: str) -> str:
    cleaned = clean_mail_body(m.body)
    who = "自分から送信" if m.direction == "outbound" else "相手から返信"
    stamp = m.at.astimezone(JST).strftime("%Y/%m/%d %H:%M")
    head = f"### {stamp}｜{vendor_name}｜{who}｜{make_summary(cleaned.text)}"
    note = f"\n\n_（{cleaned.folded_note()}）_" if cleaned.folded_note() else ""
    subj = f"**件名**: {m.subject}\n" if m.subject else ""
    return f"{head}\n<!-- gmail:{m.msg_id} -->\n\n{subj}{cleaned.text}{note}\n\n---"


def new_file_text(vendor: VendorTarget, my_replies: int, threshold: int, today: str) -> str:
    return (
        f"# {vendor.name} やり取りメモ（業者開拓・履歴用）\n\n"
        f"<!-- vendor_email: {vendor.email} -->\n"
        + (f"<!-- vendor_id: {vendor.vendor_id} -->\n" if vendor.vendor_id else "")
        + "\n"
        f"- 業者開拓（516）から {today} に新設。自分の返信が {my_replies} 回（しきい値 {threshold} 回）になったため。\n"
        "- このMDは履歴のみ。送信は Gmail（estate）または Slack の業者返信カードから。\n"
        "- 新しいメールは朝の業者返信取込（jarvis_vendor_thread_folder.py）が `## やり取り（時系列）` の直下に足す。"
        "引用（過去メールの > 行）と署名は省いて書く。\n\n"
        f"{TIMELINE_HEADING}\n"
    )


def insert_blocks(content: str, blocks_new_first: list[str]) -> str:
    """見出し直下に新しい順で差し込む。"""
    if not blocks_new_first:
        return content
    m = re.search(r"(?m)^## やり取り（時系列）[ \t]*$", content)
    joined = "\n\n".join(blocks_new_first)
    if not m:
        return content.rstrip() + f"\n\n{TIMELINE_HEADING}\n\n{joined}\n"
    pos = m.end()
    rest = content[pos:].lstrip("\n")
    return content[:pos] + "\n\n" + joined + ("\n\n" + rest if rest else "\n")


def existing_ids(content: str) -> set[str]:
    return set(GMAIL_ID_RE.findall(content or ""))


def plan_write(
    vendor: VendorTarget,
    msgs: list[ThreadMessage],
    *,
    existing_content: str | None,
    threshold: int,
    today: str,
) -> tuple[str | None, int, int]:
    """(書く内容 or None, 自分の返信数, 追記した件数)。フォルダが無く未達なら None。"""
    mine = count_my_replies(msgs)
    if existing_content is None and mine < threshold:
        return None, mine, 0
    base = existing_content if existing_content is not None else new_file_text(vendor, mine, threshold, today)
    have = existing_ids(base)
    fresh = [m for m in sorted(msgs, key=lambda x: x.at, reverse=True) if m.msg_id not in have]
    if not fresh:
        return (None if existing_content is not None else base), mine, 0
    return insert_blocks(base, [format_block(m, vendor.name) for m in fresh]), mine, len(fresh)


# ---------------------------------------------------------------- OneDrive（Mac ローカル同期フォルダ）


def partner_base() -> Path:
    """パートナー相談フォルダ: YORITOORI_BASE_PATH → JARVIS_ONEDRIVE_ROOT の下 → ホームの OneDrive の下。"""
    base = path_setting(PARTNER_BASE_ENV)
    if base:
        return base
    root = path_setting(ONEDRIVE_ROOT_ENV) or Path.home() / "Library/CloudStorage/OneDrive-個人用"
    return root / PARTNER_BASE_REL


def new_thread_path(base: Path, vendor: VendorTarget) -> Path:
    """新しい業者の md の場所。同名の別業者・別アドレスの md があれば、名前を足して避ける（上書きしない）。"""
    name = safe_folder_name(vendor.name)
    local = vendor.email.split("@")[0]
    for tail in ("", vendor.vendor_id[:20], local[:20], f"{vendor.vendor_id}_{local}"[:60]):
        md = base / (name + (f"_{re.sub(r'[^0-9A-Za-z._-]', '_', tail)}" if tail else "")) / YORITOORI_FILENAME
        if not md.exists():
            return md
    raise SetupError("同じ名前のやり取りフォルダが既にあり、新しい名前を決められません")


def write_md(path: Path, text: str) -> None:
    """一時ファイル → 置き換え。途中で止まっても、今までの履歴を壊さない。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def scan_existing_folders(base: Path) -> dict[str, Path]:
    """V_ フォルダの md 冒頭の vendor_email → md のパス。"""
    out: dict[str, Path] = {}
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        if not d.is_dir() or not d.name.startswith(FOLDER_PREFIX):
            continue
        md = d / YORITOORI_FILENAME
        if not md.is_file():
            continue
        head = md.read_text(encoding="utf-8", errors="replace")[:2000]
        for k, v in META_RE.findall(head):
            if k == "vendor_email":
                out[v.lower()] = md
    return out


# ---------------------------------------------------------------- Gmail（estate・読むだけ）


def token_path() -> Path:
    return (path_setting(TOKEN_DIR_ENV) or MANUAL) / TOKEN_NAME


def token_problem(path: Path) -> str:
    """token のファイルだけを見る。使えそうなら空（通信しない。値は出さない）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # Credentials.from_authorized_user_file が求める項目
        lacking = [k for k in ("refresh_token", "client_id", "client_secret") if not data.get(k)]
    except FileNotFoundError:
        return f"が無い（置き場は {TOKEN_DIR_ENV} で変えられる）"
    except (OSError, ValueError, AttributeError):
        return "を読めない"
    return f"に {'・'.join(lacking)} が無い（再認可が要る）" if lacking else ""


def gmail_service() -> tuple[Any, str]:
    """(Gmail, 自分のアドレス)。token が使えない時は、同意の画面を開かずに止まる。"""
    path = token_path()
    problem = token_problem(path)
    if problem:
        raise SetupError(f"{TOKEN_NAME} {problem}")
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as exc:
            raise SetupError(f"{TOKEN_NAME} の期限が切れています（再認可が要る）") from exc
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return svc, own_address(svc)


def own_address(svc: Any) -> str:
    """token のアカウント。設定と違えば止まる（送信・受信の向きと返信数を取り違えるため）。"""
    mine = str(svc.users().getProfile(userId="me").execute().get("emailAddress") or "").lower()
    if not mine:
        raise SetupError("token のアカウントを確かめられません")
    expected = setting(ACCOUNT_ENV).lower()
    if expected and expected != mine:
        raise SetupError(f"token のアカウントが {ACCOUNT_ENV} と違います")
    return mine


def _header(headers: list[dict], name: str) -> str:
    for h in headers or []:
        if (h.get("name") or "").lower() == name:
            return h.get("value") or ""
    return ""


def message_text(payload: dict) -> str:
    plain: list[str] = []
    html: list[str] = []
    stack = [payload]
    while stack:
        p = stack.pop(0)
        data = (p.get("body") or {}).get("data")
        mime = (p.get("mimeType") or "").lower()
        if data:
            try:
                txt = base64.urlsafe_b64decode(data).decode("utf-8", "replace")
            except Exception:
                txt = ""
            if "text/plain" in mime:
                plain.append(txt)
            elif "text/html" in mime:
                html.append(txt)
        stack.extend(p.get("parts") or [])
    if plain:
        return "\n".join(plain)
    return html_to_text("\n".join(html)) if html else ""


def dedupe_and_filter(msgs: list[ThreadMessage], is_newsletter: Any = None) -> list[ThreadMessage]:
    """メルマガ（業者の一斉配信）と、同じ時刻・向き・件名・本文の二重配信を外す。"""
    out: list[ThreadMessage] = []
    seen: set[tuple[str, str, str, str]] = set()
    for m in sorted(msgs, key=lambda x: x.at):
        if m.direction == "inbound" and is_newsletter and is_newsletter(m.subject, m.body):
            continue
        key = (m.at.strftime("%Y%m%d%H%M"), m.direction, m.subject.strip(), clean_mail_body(m.body).text[:500])
        if key in seen:
            continue
        seen.add(key)
        out.append(m)
    return out


def fetch_vendor_messages(svc: Any, my_email: str, vendor_email: str, *, days: int, limit: int) -> list[ThreadMessage]:
    # メルマガ判定は業者返信取込と同じもの（2026-11-21。メルマガは返信に数えない）
    from jarvis_kurashift_vendor_reply_triage import is_vendor_newsletter

    q = f"(from:{vendor_email} OR to:{vendor_email}) newer_than:{max(1, days)}d"
    resp = svc.users().messages().list(userId="me", q=q, maxResults=min(100, limit)).execute()
    out: list[ThreadMessage] = []
    for ref in (resp.get("messages") or [])[:limit]:
        full = svc.users().messages().get(userId="me", id=ref["id"], format="full").execute()
        labels = set(full.get("labelIds") or [])
        if "DRAFT" in labels or "SPAM" in labels or "TRASH" in labels:
            continue
        pl = full.get("payload") or {}
        headers = pl.get("headers") or []
        _, frm = parseaddr(_header(headers, "from"))
        frm = (frm or "").lower()
        tos = [a.lower() for _, a in getaddresses([_header(headers, "to"), _header(headers, "cc")])]
        if frm == my_email:
            if vendor_email not in tos:
                continue
            direction = "outbound"
        elif frm == vendor_email:
            direction = "inbound"
        else:
            continue
        at = datetime.fromtimestamp(int(full.get("internalDate") or 0) / 1000, tz=JST)
        out.append(
            ThreadMessage(
                msg_id=str(full.get("id")),
                at=at,
                direction=direction,
                subject=_header(headers, "subject"),
                body=message_text(pl)[:20000],
                from_addr=frm,
            )
        )
    return dedupe_and_filter(out, is_vendor_newsletter)


# ---------------------------------------------------------------- Supabase


def missing_supabase_message() -> str:
    """足りない設定の名前だけを知らせる文（値は出さない）。そろっていれば空。"""
    missing = [name for name in SUPABASE_ENVS if not setting(name)]
    return f"設定が足りません: {'・'.join(missing)}" if missing else ""


def _sb() -> Any:
    problem = missing_supabase_message()
    if problem:
        raise SetupError(problem)
    from supabase import create_client

    return create_client(*(setting(name) for name in SUPABASE_ENVS))


def targets_from_supabase(sb: Any, *, days: int) -> list[dict[str, Any]]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    r = (
        sb.table("triage_items")
        .select("id,partner,from_email,payload,updated_at")
        .eq("payload->>re_vendor_reply", "true")
        .gte("updated_at", since)
        .order("updated_at", desc=True)
        .limit(300)
        .execute()
    )
    return list(r.data or [])


def merge_targets(rows: Iterable[dict[str, Any]], folders: dict[str, Path]) -> dict[str, VendorTarget]:
    out: dict[str, VendorTarget] = {}
    for row in rows:
        email = str(row.get("from_email") or "").strip().lower()
        if not email or "@" not in email or SHARED_SENDER_RE.search(email):
            continue
        pl = row.get("payload") or {}
        name = str(row.get("partner") or pl.get("vendor_name") or email.split("@")[1])
        t = out.setdefault(email, VendorTarget(email=email, name=name, vendor_id=str(pl.get("vendor_id") or "")))
        if row.get("id"):
            t.triage_ids.append(str(row["id"]))
    for email, md in folders.items():
        if email in out:
            continue
        head = md.read_text(encoding="utf-8", errors="replace")[:2000]
        title = re.search(r"^#\s+(.+?)\s+やり取りメモ", head, re.M)
        meta = dict(META_RE.findall(head))
        out[email] = VendorTarget(
            email=email,
            name=title.group(1) if title else md.parent.name[len(FOLDER_PREFIX):],
            vendor_id=meta.get("vendor_id", ""),
        )
    return out


def mark_triage(sb: Any, ids: list[str], info: dict[str, Any], *, dry_run: bool) -> None:
    if dry_run or not ids:
        return
    for rid in ids:
        r = sb.table("triage_items").select("payload").eq("id", rid).maybe_single().execute()
        pl = dict(((r.data if r else None) or {}).get("payload") or {})
        pl["vendor_thread"] = info
        sb.table("triage_items").update({"payload": pl}).eq("id", rid).execute()


# ---------------------------------------------------------------- 実行


def run(
    *,
    dry_run: bool,
    threshold: int,
    days: int,
    rows: list[dict[str, Any]] | None = None,
    only_email: str | None = None,
    per_vendor_limit: int = 60,
) -> dict[str, int]:
    stats = {"vendors": 0, "created": 0, "appended": 0, "below": 0, "fail": 0}
    base = partner_base()
    if not base.is_dir():
        raise SetupError(f"パートナー相談フォルダが見つかりません（置き場は {PARTNER_BASE_ENV} で変えられる）")
    base_rel = PARTNER_BASE_REL if base.as_posix().endswith(PARTNER_BASE_REL) else base.name
    folders = scan_existing_folders(base)
    sb = _sb()
    src_rows = list(rows or [])
    try:
        src_rows += targets_from_supabase(sb, days=days)
    except Exception as e:  # 読めなくても、渡された行と今あるフォルダの分は続ける（失敗には数える）
        stats["fail"] += 1
        print(f"# supabase targets fail: {error_label(e)}", file=sys.stderr)
    targets = merge_targets(src_rows, folders)
    if only_email:
        only = only_email.strip().lower()
        if SHARED_SENDER_RE.search(only):
            print("# skip shared sender（複数の会社が使う自動配信のアドレス）", file=sys.stderr)
            return stats
        targets = {k: v for k, v in targets.items() if k == only} or {only: VendorTarget(email=only, name=only.split("@")[1])}
    svc, my_email = gmail_service()
    today = datetime.now(JST).strftime("%Y-%m-%d")
    for email, vendor in targets.items():
        stats["vendors"] += 1
        try:
            msgs = fetch_vendor_messages(svc, my_email, email, days=365, limit=per_vendor_limit)
            md = folders.get(email)
            existing = md.read_text(encoding="utf-8") if md else None
            content, mine, added = plan_write(vendor, msgs, existing_content=existing, threshold=threshold, today=today)
            folder_name = md.parent.name if md else None
            if content is not None:
                if md is None:
                    md = new_thread_path(base, vendor)
                    folder_name = md.parent.name
                    stats["created"] += 1
                    print(f"# create {folder_name} replies={mine} msgs={len(msgs)}")
                else:
                    stats["appended"] += 1
                    print(f"# append {folder_name} +{added}")
                if not dry_run:
                    write_md(md, content)
            elif md is None:
                stats["below"] += 1
                print(f"# below {vendor.name} replies={mine}/{threshold}")
            info = {
                "my_replies": mine,
                "threshold": threshold,
                "folder": folder_name,
                "folder_rel": f"{base_rel}/{folder_name}/{YORITOORI_FILENAME}" if folder_name else None,
                "messages": len(msgs),
                "synced_at": datetime.now(timezone.utc).isoformat(),
            }
            mark_triage(sb, vendor.triage_ids, info, dry_run=dry_run)
        except Exception as e:
            stats["fail"] += 1
            print(f"# vendor thread fail {vendor.name}: {error_label(e)}", file=sys.stderr)
    return stats


def check() -> int:
    """設定・token・置き場だけを見る（通信・書き込みなし。値・場所は出さない）。"""
    ok = True

    def line(problem: str, label: str, good: str) -> None:
        nonlocal ok
        ok = ok and not problem
        print(f"NG {label}: {problem}" if problem else f"OK {label}: {good}")

    line(missing_supabase_message(), "Supabase", "設定あり（つながるかは実行時に分かる）")
    problem = token_problem(token_path())
    line(f"{TOKEN_NAME} {problem}" if problem else "", "Gmail の token", "あり（有効かどうかは実行時に分かる）")
    base = partner_base()
    line("" if base.is_dir() else f"見つからない（置き場は {PARTNER_BASE_ENV} で変えられる）", "パートナー相談フォルダ", "あり")
    lacking = [m for m in ("supabase", "googleapiclient", "google_auth_httplib2") if not importlib.util.find_spec(m)]
    line(f"{'・'.join(lacking)} が無い（別の Python で動かす）" if lacking else "", "Python の部品", "あり")
    if not setting(ACCOUNT_ENV):
        print(f"-- {ACCOUNT_ENV}: 無い（任意。token のアカウントの取り違えを確かめられない）")
    raw = setting(MIN_REPLIES_ENV)
    if raw and not (raw.isdigit() and int(raw) > 0):
        print(f"-- {MIN_REPLIES_ENV}: 1 以上の整数ではないので使わない")
    print(f"-- しきい値: 自分の返信 {min_replies_setting()} 回")
    return 0 if ok else 1


def positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise ValueError
    return value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="業者開拓のやり取りを OneDrive のやり取りフォルダへ")
    ap.add_argument("--check", action="store_true", help="設定・token・置き場の確認だけ（通信・書き込みなし）")
    ap.add_argument("--apply", action="store_true", help="★本当に書き込む（既定は dry-run）")
    ap.add_argument("--dry-run", action="store_true", help="予定を見るだけ（既定。--apply と一緒でもこちらが勝つ）")
    ap.add_argument("--min-replies", type=positive_int, help="フォルダを作る自分の返信数（1 以上。無ければ設定の値）")
    ap.add_argument("--days", type=positive_int, default=90, help="Supabase の業者返信を何日さかのぼって対象にするか")
    ap.add_argument("--email", help="この業者アドレスだけ")
    args = ap.parse_args(argv)
    if args.check:
        return check()
    if args.email is not None and not re.fullmatch(r"[^\s@()]+@[^\s@()]+", args.email.strip()):
        ap.error("--email はメールアドレス1つで指定してください")
    dry = args.dry_run or not args.apply
    threshold = min_replies_setting(args.min_replies)
    try:
        stats = run(dry_run=dry, threshold=threshold, days=args.days, only_email=args.email)
    except Exception as e:
        print(f"❌ 途中で止まりました: {error_label(e)}", file=sys.stderr)
        return 1
    print(f"📎 vendor thread folder (threshold={threshold}{' dry-run' if dry else ''}): {stats}")
    return 0 if stats["fail"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

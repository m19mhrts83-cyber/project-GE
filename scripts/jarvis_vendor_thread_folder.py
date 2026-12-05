#!/usr/bin/env python3
"""業者開拓のやり取りを、松野さんが数回返したら OneDrive のやり取りフォルダへ残す。

2026-12-04 松野さん（#consult）:
  新規業者とのやり取りで私が3回くらい応答したら、215神大家さん・パートナーやり取りへ
  フォルダを新設し、やり取りがスレッド形式で確認できるようにしてほしい。

決めたこと（報告済み・変えるならここと 516 flow.md）:
  - 「松野さんの応答」= estate Gmail で、その業者から最初にメールが届いた後に
    松野さん（estate）からその業者へ送ったメールの数。最初の問合せ（S2 送付）は数えない。
    Slack の「この草案で送信」も Gmail 送信なので数に入る。
  - しきい値の既定は 3。`config/kurashift_re_vendor_reply_template.yaml` の
    `settings.thread_folder_min_replies`、環境変数 JARVIS_VENDOR_THREAD_MIN_REPLIES、
    または --min-replies で変える（後ろほど優先）。
  - 置き場所 = 既存のパートナーやり取りと同じ
    `215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談/V_<業者名>/5.やり取り.md`。
    P 番号（連絡先一覧の名簿）とは別の「V_」で始め、パートナー名簿には足さない
    （足すと業者返信カードが #consult に出なくなるため）。
  - 書き方は既存の 5.やり取り.md と同じ（見出し `### 日時｜相手名｜相手から返信/自分から送信｜要約`、
    新しい順、`---` 区切り）。各見出しの下に `<!-- gmail:<id> -->` を入れて二重追記を防ぐ。
  - フォルダができた業者は、以後は件数に関係なく新しいメールを追記する。
  - 結果は triage_items.payload.vendor_thread（my_replies / folder / threshold / synced_at）に書き、
    Slack カードとダッシュボードが読む。

対外送信はしない（Gmail は読むだけ）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_thread_folder.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_thread_folder.py --apply
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_thread_folder.py --apply --email someone@example.jp

正本: 516_業者開拓フォロー係/flow.md「業者返信の全文表示とやり取りフォルダ」
"""
from __future__ import annotations

import argparse
import base64
import os
import re
import sys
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

from jarvis_vendor_mail_text import clean_mail_body, html_to_text  # noqa: E402

PARTNER_BASE_REL = "215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"
ONEDRIVE_ROOT = Path(
    os.environ.get("JARVIS_ONEDRIVE_ROOT")
    or (Path.home() / "Library/CloudStorage/OneDrive-個人用")
)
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
    env = (os.environ.get("JARVIS_VENDOR_THREAD_MIN_REPLIES") or "").strip()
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
        f"- 業者開拓（516）から {today} に新設。松野さんの返信が {my_replies} 回（しきい値 {threshold} 回）になったため。\n"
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
    """(書く内容 or None, 松野さんの返信数, 追記した件数)。フォルダが無く未達なら None。"""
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
    return ONEDRIVE_ROOT / PARTNER_BASE_REL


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
    # メルマガ判定は業者返信取込と同じもの（2026-11-21 松野さん「メルマガ。リアクション不要」）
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


def _sb():
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None
    return create_client(url, key)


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
    if dry_run or not sb or not ids:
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
    from jarvis_kurashift_vendor_reply_triage import gmail_service

    stats = {"vendors": 0, "created": 0, "appended": 0, "below": 0, "fail": 0}
    base = partner_base()
    if not base.is_dir():
        print(f"# OneDrive のやり取り置き場が見つかりません（Mac 以外では動かない）: {base}", file=sys.stderr)
        stats["fail"] += 1
        return stats
    folders = scan_existing_folders(base)
    sb = _sb()
    src_rows = list(rows or [])
    if sb is not None:
        try:
            src_rows += targets_from_supabase(sb, days=days)
        except Exception as e:  # 読めなくても今回の行だけで続ける
            print(f"# supabase targets fail: {e}", file=sys.stderr)
    targets = merge_targets(src_rows, folders)
    if only_email:
        only = only_email.strip().lower()
        if SHARED_SENDER_RE.search(only):
            print(f"# skip shared sender: {only}", file=sys.stderr)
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
                    folder = base / safe_folder_name(vendor.name)
                    if (folder / YORITOORI_FILENAME).exists():  # 同名の別業者
                        folder = base / f"{safe_folder_name(vendor.name)}_{(vendor.vendor_id or email.split('@')[0])[:20]}"
                    md = folder / YORITOORI_FILENAME
                    folder_name = folder.name
                    stats["created"] += 1
                    print(f"# create {folder_name} replies={mine} msgs={len(msgs)}")
                else:
                    stats["appended"] += 1
                    print(f"# append {folder_name} +{added}")
                if not dry_run:
                    md.parent.mkdir(parents=True, exist_ok=True)
                    md.write_text(content, encoding="utf-8")
            elif md is None:
                stats["below"] += 1
                print(f"# below {vendor.name} replies={mine}/{threshold}")
            info = {
                "my_replies": mine,
                "threshold": threshold,
                "folder": folder_name,
                "folder_rel": f"{PARTNER_BASE_REL}/{folder_name}/{YORITOORI_FILENAME}" if folder_name else None,
                "messages": len(msgs),
                "synced_at": datetime.now(timezone.utc).isoformat(),
            }
            mark_triage(sb, vendor.triage_ids, info, dry_run=dry_run)
        except Exception as e:
            stats["fail"] += 1
            print(f"# vendor thread fail {vendor.name}: {e}", file=sys.stderr)
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="業者開拓のやり取りを OneDrive のやり取りフォルダへ")
    ap.add_argument("--apply", action="store_true", help="書き込む（既定は dry-run）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-replies", type=int, default=None, help="フォルダを作る松野さんの返信数（既定3）")
    ap.add_argument("--days", type=int, default=90, help="Supabase の業者返信を何日さかのぼって対象にするか")
    ap.add_argument("--email", help="この業者アドレスだけ")
    args = ap.parse_args(argv)
    dry = args.dry_run or not args.apply
    threshold = min_replies_setting(args.min_replies)
    stats = run(dry_run=dry, threshold=threshold, days=args.days, only_email=args.email)
    print(f"📎 vendor thread folder (threshold={threshold}{' dry-run' if dry else ''}): {stats}")
    return 0 if stats["fail"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

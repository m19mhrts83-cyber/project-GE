#!/usr/bin/env python3
"""
Mac の iMessage/SMS（chat.db）から受信メッセージと、iPhone/Mac から自分で送った
メッセージ（is_from_me=1）を取得し、連絡先一覧の phones と照合して
該当フォルダの やり取り.md に追記する。

見出しの区別（下流の夜の仕分け・台帳はこの語で送受信を見分ける）:
  受信: ### 日時｜相手名｜相手から返信（SMS/iMessage）｜要約
  送信: ### 日時｜相手名｜自分から送信（SMS/iMessage）｜要約
送信文は、yoritoori_send.py 等が送る前に書いた「自分から送信」と同じ文が
前後 SENT_DEDUP_MINUTES 分以内にあれば書かない（二重保存を防ぐ）。

添付は message_attachment_join 経由で取得し、
1.受信添付(Stock)/YYYY-MM-DD/ へコピー（Gmail / Chatwork と同様）。

前提:
  - Mac で iMessage が有効で、iPhone と同期されていること
  - フルディスクアクセスを Terminal/Cursor に付与済み
  - 連絡先一覧.yaml の phones に電話番号を登録済み
  - pip install -r requirements_gmail.txt 済み（PyYAML 使用）

使い方:
  python imessage_to_yoritoori.py
  python imessage_to_yoritoori.py --backfill-attachments
  python imessage_to_yoritoori.py --backfill-attachments --partner LEAF
  python imessage_to_yoritoori.py --backfill-sent --since 2026-05-01 --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

import yaml

# 設定
SCRIPT_DIR = Path(__file__).resolve().parent
from yoritoori_utils import (  # noqa: E402
    find_timeline_heading,
    YORITOORI_FILENAME,
    default_yoritoori_base_dir,
    make_summary,
    mirror_yoritoori_md_to_gitrepos,
    parse_received_date_folder,
    resolve_incoming_attach_date_dir,
)

BASE_DIR = default_yoritoori_base_dir()
CONTACT_YAML = BASE_DIR / "000_共通" / "連絡先一覧.yaml"
CHAT_DB = Path.home() / "Library" / "Messages" / "chat.db"
PROCESSED_JSON = Path.home() / ".cursor" / "imessage_processed.json"

# Apple date epoch: 2001-01-01 00:00:00 UTC
APPLE_EPOCH = 978307200

SOURCE_LABEL = "SMS/iMessage"
RECEIVED_LABEL = f"相手から返信（{SOURCE_LABEL}）"
SENT_LABEL = f"自分から送信（{SOURCE_LABEL}）"
# 送信文の二重保存判定の幅（分）。送る前に書く経路と chat.db の時刻のずれを吸収する
SENT_DEDUP_MINUTES = 15
# 送信文の二重判定で比べる本文の先頭文字数
SENT_DEDUP_PREFIX = 40

# 既存の送信見出しの言い方（経路ごとに揺れがある）
_SENT_LABEL_RE = re.compile(r"(自分|こちら)から(送信|返信)")

_HEADING_RE = re.compile(
    r"^### (\d{4}/\d{2}/\d{2})(?: (\d{1,2}:\d{2}))?｜[^｜\n]*｜([^｜\n]*)｜", re.M
)


def normalize_phone(phone):
    """電話番号を数字のみに正規化。09012345678 と +819012345678 を統一。"""
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("81") and len(digits) > 10:
        return digits  # +81...
    if digits.startswith("0") and len(digits) == 10 or len(digits) == 11:
        return "81" + digits.lstrip("0")  # 090... -> 8190...
    return digits


def format_date_from_apple_ns(ns):
    """Apple の日付（ナノ秒、2001-01-01 からの経過）を YYYY/MM/DD HH:MM に変換。"""
    if ns is None:
        return datetime.now().strftime("%Y/%m/%d %H:%M")
    try:
        sec = int(ns) / 1_000_000_000 + APPLE_EPOCH
        dt = datetime.fromtimestamp(sec)
        return dt.strftime("%Y/%m/%d %H:%M")
    except (ValueError, OSError):
        return datetime.now().strftime("%Y/%m/%d %H:%M")


def load_processed():
    """処理済みメッセージ ROWID の最大値を取得。"""
    if not PROCESSED_JSON.exists():
        return 0
    try:
        data = json.loads(PROCESSED_JSON.read_text(encoding="utf-8"))
        return data.get("max_rowid", 0)
    except (json.JSONDecodeError, OSError):
        return 0


def save_processed(max_rowid):
    """処理済みの最大 ROWID を保存。"""
    PROCESSED_JSON.parent.mkdir(parents=True, exist_ok=True)
    PROCESSED_JSON.write_text(
        json.dumps({"max_rowid": max_rowid}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def try_parse_attributed_body(blob):
    """attributedBody（NSAttributedString の typedstream）から本文を取り出す。

    typedstream では ``NSString`` の直後に ``+`` (0x2b) があり、その次の1バイトが長さ:
    0x81 なら次2バイトLE、0x82 なら次4バイトLE、それ以外はその値そのもの。
    続くバイト列が UTF-8 の本文。

    旧実装の ASCII フォールバック（``[\\x20-\\x7e]{4,}``）は
    ``#$_NS.rangeval.length_NS.rangeval.location…`` のような化けを書き込むため廃止。
    復元できないときは None を返し、呼び出し側でスキップさせる。
    """
    if not blob:
        return None
    data = blob if isinstance(blob, bytes) else str(blob).encode("utf-8", "ignore")
    i = data.find(b"NSString")
    if i < 0:
        return None
    p = data.find(b"\x2b", i)
    if p < 0 or p + 1 >= len(data):
        return None
    f = data[p + 1]
    if f < 0x80:
        length, start = f, p + 2
    elif f == 0x81:
        length, start = int.from_bytes(data[p + 2 : p + 4], "little"), p + 4
    elif f == 0x82:
        length, start = int.from_bytes(data[p + 2 : p + 6], "little"), p + 6
    else:
        return None
    raw = data[start : start + length]
    if not raw:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    # NUL 等の制御文字を除去（改行・タブは残す）
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 0x20)
    text = text.replace("\uFFFD", "").strip()
    return text or None


def sanitize_filename(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*]', "_", name or "")
    s = re.sub(r"\s+", "_", s.strip())
    return s or "attachment"


def ensure_incoming_stock_dir(partner_folder: Path) -> Path:
    """1.受信添付(Stock) を用意（未作成時に「添付」へ落ちないようにする）。"""
    partner_folder = Path(partner_folder)
    stock = partner_folder / "1.受信添付(Stock)"
    if not stock.exists():
        alt = partner_folder / "添付"
        if not (alt.exists() and alt.is_dir()):
            stock.mkdir(parents=True, exist_ok=True)
    return stock


def fetch_attachments_for_message(conn, message_rowid: int) -> list[tuple[Path, str]]:
    """
    message_id に紐づく添付を返す。
    戻り値: [(src_path, display_name), ...]（ファイルが存在するもののみ）
    """
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT a.filename, a.transfer_name, a.mime_type, a.is_sticker
            FROM attachment a
            JOIN message_attachment_join maj ON maj.attachment_id = a.ROWID
            WHERE maj.message_id = ?
            """,
            (message_rowid,),
        )
        rows = cur.fetchall()
    except sqlite3.OperationalError:
        # 古いスキーマ等
        try:
            cur.execute(
                """
                SELECT a.filename, a.transfer_name, a.mime_type, 0
                FROM attachment a
                JOIN message_attachment_join maj ON maj.attachment_id = a.ROWID
                WHERE maj.message_id = ?
                """,
                (message_rowid,),
            )
            rows = cur.fetchall()
        except sqlite3.OperationalError as e:
            print(f"  添付クエリ失敗 message_id={message_rowid}: {e}", file=sys.stderr)
            return []

    out: list[tuple[Path, str]] = []
    for filename, transfer_name, _mime, is_sticker in rows:
        if is_sticker:
            continue
        raw_path = (filename or "").strip()
        if not raw_path:
            continue
        src = Path(os.path.expanduser(raw_path))
        if not src.is_file():
            print(f"  添付ファイル不在: {src}", file=sys.stderr)
            continue
        display = (transfer_name or src.name or "attachment").strip()
        out.append((src, display))
    return out


def save_imessage_attachments(
    folder_path: str, date_str: str, items: list[tuple[Path, str]]
) -> list[str]:
    """
    iMessage 添付を 1.受信添付(Stock)/YYYY-MM-DD/ にコピー。
    戻り値: MD 用相対パス ["YYYY-MM-DD/保存名", ...]
    """
    if not items:
        return []

    partner_dir = BASE_DIR / folder_path
    ensure_incoming_stock_dir(partner_dir)
    attach_dir = resolve_incoming_attach_date_dir(partner_dir, date_str)
    date_folder = parse_received_date_folder(date_str)
    date_prefix = date_str.replace("/", "").replace(" ", "_")

    saved: list[str] = []
    for i, (src, display_name) in enumerate(items):
        safe = sanitize_filename(display_name or src.name)
        ext = os.path.splitext(safe)[1] or src.suffix
        base_name = os.path.splitext(safe)[0]
        if len(items) > 1:
            dest_path = attach_dir / f"{date_prefix}_{base_name}_{i + 1}{ext}"
        else:
            dest_path = attach_dir / f"{date_prefix}_{safe}"

        try:
            src_size = src.stat().st_size
        except OSError:
            print(f"  添付読取失敗: {src}", file=sys.stderr)
            continue

        counter = 0
        while dest_path.exists():
            try:
                if dest_path.stat().st_size == src_size:
                    break
            except OSError:
                pass
            counter += 1
            dest_path = attach_dir / f"{dest_path.stem}_{counter}{dest_path.suffix}"

        if not dest_path.exists() or dest_path.stat().st_size != src_size:
            shutil.copy2(src, dest_path)

        rel = f"{date_folder}/{dest_path.name}"
        saved.append(rel)
        print(f"  添付保存: {folder_path}/1.受信添付(Stock)/{rel}")

    return saved


def _attach_block(attachment_names: list[str] | None) -> str:
    if not attachment_names:
        return ""
    return "\n**添付ファイル**: " + ", ".join(attachment_names) + "（添付フォルダに保存）\n"


def _sent_attach_block(attachment_names: list[str] | None) -> str:
    if not attachment_names:
        return ""
    return "\n**添付ファイル**: " + ", ".join(attachment_names) + "（送信分・ファイルは保存しない）\n"


def _norm_body(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", "", t)


def _parse_heading_dt(date_part: str, time_part: str | None) -> datetime | None:
    try:
        if time_part:
            return datetime.strptime(f"{date_part} {time_part}", "%Y/%m/%d %H:%M")
        return datetime.strptime(date_part, "%Y/%m/%d")
    except ValueError:
        return None


def iter_md_blocks(content: str):
    """やり取り.md の見出しブロックを (日時, 種別ラベル, 本文) で返す。"""
    matches = list(_HEADING_RE.finditer(content))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        body = content[m.end() : end]
        nl = body.find("\n")
        body = body[nl + 1 :] if nl >= 0 else ""
        cut = body.find("\n---")
        if cut >= 0:
            body = body[:cut]
        yield _parse_heading_dt(m.group(1), m.group(2)), m.group(3), body


def sent_already_recorded(content: str, date_str: str, body: str) -> bool:
    """同じ送信文が送信見出し（自分から送信／こちらから送信 等）で近い時刻に書かれていれば True。"""
    try:
        when = datetime.strptime(date_str, "%Y/%m/%d %H:%M")
    except ValueError:
        return False
    want = _norm_body(body)[:SENT_DEDUP_PREFIX]
    if not want:
        return False
    window = timedelta(minutes=SENT_DEDUP_MINUTES)
    for dt, label, existing in iter_md_blocks(content):
        if not _SENT_LABEL_RE.search(label) or dt is None:
            continue
        # 時刻なし見出し（日付だけ）は同じ日なら近いとみなす
        if dt.hour == 0 and dt.minute == 0 and dt.date() == when.date():
            pass
        elif abs(dt - when) > window:
            continue
        have = _norm_body(existing)
        if want in have or (have and have[:SENT_DEDUP_PREFIX] in _norm_body(body)):
            return True
    return False


def _insert_block(content: str, block: str, date_str: str, *, sorted_insert: bool) -> str:
    """時系列見出しの直後（新しい順の先頭）へ入れる。sorted_insert なら日時の位置へ入れる。"""
    marker = "## やり取り（時系列）"
    head = find_timeline_heading(content)
    if head < 0:
        return content + block
    if sorted_insert:
        try:
            when = datetime.strptime(date_str, "%Y/%m/%d %H:%M")
        except ValueError:
            when = None
        if when is not None:
            for m in _HEADING_RE.finditer(content, head):
                dt = _parse_heading_dt(m.group(1), m.group(2))
                if dt is not None and dt <= when:
                    pos = m.start()
                    return content[:pos] + block.strip() + "\n\n" + content[pos:]
            return content.rstrip() + "\n\n" + block.strip() + "\n"
    pos = head + len(marker)
    return content[:pos].rstrip() + "\n\n" + block.strip() + "\n\n" + content[pos:].lstrip()


def append_to_yoritoori(
    folder_path,
    partner_name,
    date_str,
    body,
    source=SOURCE_LABEL,
    *,
    attachment_names: list[str] | None = None,
    is_sent: bool = False,
    sorted_insert: bool = False,
    dry_run: bool = False,
):
    """やり取り.md に1通追記。戻り値: "appended" / "duplicate" / "missing"。"""
    md_path = BASE_DIR / folder_path / YORITOORI_FILENAME
    if not md_path.exists():
        print(f"{YORITOORI_FILENAME} が見つかりません: {md_path}", file=sys.stderr)
        return "missing"

    content = md_path.read_text(encoding="utf-8")
    if is_sent and sent_already_recorded(content, date_str, body):
        return "duplicate"

    summary = make_summary(body)
    if is_sent:
        label = f"自分から送信（{source}）"
        attach = _sent_attach_block(attachment_names)
    else:
        label = f"相手から返信（{source}）"
        attach = _attach_block(attachment_names)
    block = f"""

### {date_str}｜{partner_name}｜{label}｜{summary}

{body}
{attach}
---
"""
    if dry_run:
        return "appended"
    content = _insert_block(content, block, date_str, sorted_insert=sorted_insert)
    md_path.write_text(content, encoding="utf-8")
    mirror_yoritoori_md_to_gitrepos(md_path)
    return "appended"


def _load_phone_to_partner(partner_filter: str | None = None):
    contact_path = CONTACT_YAML
    if not contact_path.exists():
        raise RuntimeError(f"連絡先一覧が見つかりません: {contact_path}")

    config = yaml.safe_load(contact_path.read_text(encoding="utf-8")) or {}
    partners = config.get("partners", [])
    phone_to_partner = {}
    for p in partners:
        if partner_filter:
            key = partner_filter.lower()
            name = str(p.get("name", "")).lower()
            folder = str(p.get("folder", "")).lower()
            if key not in name and key not in folder:
                continue
        for ph in p.get("phones", []) or []:
            norm = normalize_phone(ph)
            if norm:
                phone_to_partner[norm] = p
    return phone_to_partner


def _resolve_partner(phone_to_partner, handle_id: str):
    norm_handle = normalize_phone(handle_id)
    if not norm_handle:
        return None, norm_handle
    partner = phone_to_partner.get(norm_handle)
    if not partner:
        for norm_ph, p in phone_to_partner.items():
            if norm_handle.endswith(norm_ph) or norm_ph.endswith(norm_handle):
                partner = p
                break
    return partner, norm_handle


def _open_chat_db():
    db_path = CHAT_DB
    if not db_path.exists():
        print(f"エラー: chat.db が見つかりません: {db_path}", file=sys.stderr)
        print("フルディスクアクセスを付与するか、Mac で iMessage を有効にしてください。", file=sys.stderr)
        sys.exit(1)
    try:
        conn = sqlite3.connect(str(db_path), timeout=5)
        # connect は遅延評価。フルディスクアクセスが無いとここで authorization denied になる
        conn.execute("SELECT 1 FROM message LIMIT 1").fetchone()
        print("chat.db を開けました")
        return conn
    except sqlite3.OperationalError as e:
        print(f"エラー: chat.db に接続できません: {e}", file=sys.stderr)
        print(
            "システム環境設定 → プライバシーとセキュリティ → フルディスクアクセスに Terminal/Cursor を追加してください。",
            file=sys.stderr,
        )
        sys.exit(1)


def _message_body(text, attributed_body) -> str:
    body = (text or "").strip()
    if not body and attributed_body:
        body = try_parse_attributed_body(attributed_body) or ""
    if body.replace("\uFFFD", "").strip() == "":
        return ""
    return body


def backfill_attachments(conn, phone_to_partner, *, limit: int = 500) -> int:
    """
    パートナー電話に紐づく過去メッセージの添付を Stock へコピー。
    MD への新規追記はしない（ファイル補完のみ）。
    """
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT m.ROWID, m.text, m.date, m.attributedBody, h.id
            FROM message m
            JOIN handle h ON m.handle_id = h.ROWID
            JOIN message_attachment_join maj ON maj.message_id = m.ROWID
            WHERE m.is_from_me = 0
            ORDER BY m.date DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = cur.fetchall()
    except sqlite3.OperationalError as e:
        print(f"エラー: バックフィルクエリ失敗: {e}", file=sys.stderr)
        return 0

    # 同一 message が複数行になるため ROWID で一意化
    seen: set[int] = set()
    total = 0
    for rowid, text, date_ns, attributed_body, handle_id in rows:
        if rowid in seen:
            continue
        seen.add(rowid)
        partner, _ = _resolve_partner(phone_to_partner, handle_id)
        if not partner:
            continue
        items = fetch_attachments_for_message(conn, rowid)
        if not items:
            continue
        date_str = format_date_from_apple_ns(date_ns)
        saved = save_imessage_attachments(partner["folder"], date_str, items)
        total += len(saved)
        if saved:
            body_preview = _message_body(text, attributed_body)[:30] or "（添付のみ）"
            print(f"バックフィル: {partner['name']} ({handle_id}) - {body_preview}… → {len(saved)} 件")

    return total


# 送信分のハンドル: 1対1の送信は handle_id が入るが、0 の時はチャットの相手（1人だけ）から引く
_HANDLE_EXPR = """
    COALESCE(
      h.id,
      CASE WHEN m.is_from_me = 1 THEN (
        SELECT MIN(h2.id) FROM chat_message_join cmj
        JOIN chat_handle_join chj ON chj.chat_id = cmj.chat_id
        JOIN handle h2 ON h2.ROWID = chj.handle_id
        WHERE cmj.message_id = m.ROWID
        GROUP BY cmj.chat_id
        HAVING COUNT(*) = 1
      ) END
    )
"""

# リアクション（いいね等）は送信文として残さない
_REACTION_FILTER = "AND (m.is_from_me = 0 OR COALESCE(m.associated_message_type, 0) = 0)"


def _fetch_messages(conn, where: str, params: tuple, limit: int, order: str = "DESC"):
    """(ROWID, text, date, attributedBody, handle, is_from_me) の行を返す。古いスキーマは段階的に落とす。"""
    variants = [
        ("m.attributedBody", _HANDLE_EXPR, _REACTION_FILTER),
        ("m.attributedBody", "h.id", ""),
        ("NULL", "h.id", ""),
    ]
    last_err = None
    for attr, handle, extra in variants:
        q = f"""
        SELECT m.ROWID, m.text, m.date, {attr}, {handle} AS hid, m.is_from_me
        FROM message m
        LEFT JOIN handle h ON m.handle_id = h.ROWID
        WHERE {where} {extra}
        ORDER BY m.date {order}
        LIMIT ?
        """
        try:
            return conn.execute(q, (*params, limit)).fetchall()
        except sqlite3.OperationalError as e:
            last_err = e
    raise sqlite3.OperationalError(str(last_err))


def _record_message(conn, partner, rowid, text, date_ns, attributed_body, is_from_me,
                    *, sorted_insert=False, dry_run=False) -> str:
    """1通を やり取り.md へ。戻り値: appended / duplicate / missing / skip。"""
    is_sent = bool(is_from_me)
    body = _message_body(text, attributed_body)
    items = fetch_attachments_for_message(conn, rowid)
    if not body and not items:
        return "skip"
    if not body:
        body = "（添付のみ）"
    date_str = format_date_from_apple_ns(date_ns)
    if is_sent:
        # 送った添付は自分の手元にあるので受信添付へはコピーしない。名前だけ残す
        attachment_names = [sanitize_filename(d) for _src, d in items]
    elif dry_run:
        attachment_names = [d for _src, d in items]
    else:
        attachment_names = save_imessage_attachments(partner["folder"], date_str, items)
    return append_to_yoritoori(
        partner["folder"],
        partner["name"],
        date_str,
        body,
        attachment_names=attachment_names,
        is_sent=is_sent,
        sorted_insert=sorted_insert,
        dry_run=dry_run,
    )


def sync_new_messages(conn, phone_to_partner) -> int:
    max_rowid = load_processed()

    try:
        rows = _fetch_messages(conn, "m.ROWID > ?", (max_rowid,), 100)
    except sqlite3.OperationalError as e:
        print(f"エラー: クエリ実行失敗: {e}", file=sys.stderr)
        sys.exit(1)

    counts = {"received": 0, "sent": 0, "sent_dup": 0}
    new_max_rowid = max_rowid

    for rowid, text, date_ns, attributed_body, handle_id, is_from_me in rows:
        new_max_rowid = max(new_max_rowid, rowid)

        partner, norm_handle = _resolve_partner(phone_to_partner, handle_id)
        if not norm_handle or not partner:
            continue

        result = _record_message(conn, partner, rowid, text, date_ns, attributed_body, is_from_me)
        if result == "appended":
            counts["sent" if is_from_me else "received"] += 1
        elif result == "duplicate":
            counts["sent_dup"] += 1

    appended = counts["received"] + counts["sent"]
    # 件数だけ出す（相手名・本文はログに出さない運用のため、launchd ログ確認用）
    print(
        f"chat.db 確認: 新着 {len(rows)} 件を走査（ROWID>{max_rowid}）、"
        f"追記 {appended} 件（受信 {counts['received']}・送信 {counts['sent']}）、"
        f"送信の二重で省いた {counts['sent_dup']} 件"
    )
    if appended > 0 or counts["sent_dup"] > 0:
        save_processed(new_max_rowid)

    return appended


def backfill_sent(conn, phone_to_partner, *, since: datetime, limit: int, dry_run: bool) -> dict:
    """過去の送信文（is_from_me=1）を、まだ書かれていない分だけ日時の位置へ補う。受信・添付は触らない。"""
    since_ns = int((since.timestamp() - APPLE_EPOCH) * 1_000_000_000)
    rows = _fetch_messages(conn, "m.is_from_me = 1 AND m.date >= ?", (since_ns,), limit, order="ASC")
    counts = {"scanned": 0, "appended": 0, "duplicate": 0, "skip": 0, "missing": 0}
    for rowid, text, date_ns, attributed_body, handle_id, is_from_me in rows:
        partner, norm_handle = _resolve_partner(phone_to_partner, handle_id)
        if not norm_handle or not partner:
            continue
        counts["scanned"] += 1
        result = _record_message(
            conn, partner, rowid, text, date_ns, attributed_body, 1,
            sorted_insert=True, dry_run=dry_run,
        )
        counts[result] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(
        description="iMessage/SMS をやり取り.md に追記（添付は受信添付へ保存）"
    )
    parser.add_argument("--partner", help="対象パートナー名またはフォルダ名（部分一致）")
    parser.add_argument(
        "--backfill-attachments",
        action="store_true",
        help="過去メッセージの添付を 1.受信添付(Stock) へ補完（MD 追記なし）",
    )
    parser.add_argument(
        "--backfill-sent",
        action="store_true",
        help="過去の自分の送信文を、まだ無い分だけ やり取り.md へ補う（--since から）",
    )
    parser.add_argument("--since", help="--backfill-sent の開始日 YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true", help="--backfill-sent で書かずに件数だけ出す")
    parser.add_argument(
        "--backfill-limit",
        type=int,
        default=500,
        help="バックフィルで走査する添付付きメッセージ上限（既定 500）",
    )
    args = parser.parse_args()

    try:
        phone_to_partner = _load_phone_to_partner(args.partner)
    except RuntimeError as e:
        print(f"エラー: {e}", file=sys.stderr)
        sys.exit(1)

    if not phone_to_partner:
        print("連絡先一覧に phones が1件も登録されていません（または --partner に一致なし）。")
        print("連絡先一覧.yaml の phones に電話番号を追加してください。")
        return

    conn = _open_chat_db()
    try:
        if args.backfill_attachments:
            n = backfill_attachments(
                conn, phone_to_partner, limit=max(1, args.backfill_limit)
            )
            print(
                f"\nバックフィル合計: {n} 件の添付を保存しました。"
                if n
                else "\n保存した添付はありませんでした。"
            )
            return

        if args.backfill_sent:
            if not args.since:
                print("エラー: --backfill-sent には --since YYYY-MM-DD が要ります", file=sys.stderr)
                sys.exit(2)
            since = datetime.strptime(args.since, "%Y-%m-%d")
            c = backfill_sent(
                conn, phone_to_partner, since=since,
                limit=max(1, args.backfill_limit), dry_run=args.dry_run,
            )
            mode = "（試し・書いていない）" if args.dry_run else ""
            print(
                f"送信文の補完{mode}: 該当 {c['scanned']} 件、追記 {c['appended']} 件、"
                f"既にある {c['duplicate']} 件、本文なし {c['skip']} 件、md なし {c['missing']} 件"
            )
            return

        appended = sync_new_messages(conn, phone_to_partner)
        if appended > 0:
            print(f"\n{appended} 件のメッセージをやり取りに追記しました。")
        else:
            print("連絡先一覧に一致する未読メッセージはありませんでした。")
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(e, file=sys.stderr)
        sys.exit(1)

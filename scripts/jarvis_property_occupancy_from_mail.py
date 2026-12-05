#!/usr/bin/env python3
"""
パートナーやり取り＋空室対策メール履歴から空室／入居を検知し
property_units / events / memo_log を更新。

2026-12-06〜（118 号室入居台帳）: 入居・空室の「正」は毎月の送金明細
（scripts/jarvis_property_occupancy_monthly.py）。このスクリプトは**予兆**だけを扱い、
property_units.status と property_occupancy_events は変えない。
予兆は sync_meta.occupancy_mail_signals と .jarvis_state/property_occupancy_mail.json に残し、
号室メモ（memo_log）と募集条件（家賃）だけ更新する。曖昧な候補は sync_meta.occupancy_mail_pending。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python scripts/jarvis_property_occupancy_from_mail.py
  python scripts/jarvis_property_occupancy_from_mail.py --push
  python scripts/jarvis_property_occupancy_from_mail.py --days 60 --push
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
OUT_PATH = REPO / ".jarvis_state" / "property_occupancy_mail.json"
STATE_PATH = REPO / ".jarvis_state" / "property_occupancy_mail_seen.json"

sys.path.insert(0, str(REPO / "scripts"))
from jarvis_partner_folder import folder_aliases, resolve_existing_dir  # noqa: E402

ONEDRIVE_PARTNERS = Path(
    "~/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
    "/C2_ルーティン作業/26_パートナー社への相談"
).expanduser()

CAMPAIGN_MAIL_DIR = Path(
    "~/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
    "/C2_ルーティン作業/24_空室対策メール履歴"
).expanduser()

PARTNER_FOLDERS = [
    "P102_ミニテック",
    "P104_LEAF",
    "P103_Tcell",
    "P101_ホームプランナー",
]

PROPERTY_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    # II を先に（I に誤マッチしない）
    (
        re.compile(
            r"Grandole\s*志賀本通\s*(?:II|Ⅱ|2|２)|志賀本通\s*(?:II|Ⅱ)|Grandole志賀本通II",
            re.I,
        ),
        "grandole-ii",
        "Grandole志賀本通II",
    ),
    (
        re.compile(
            r"Grandole\s*志賀本通\s*[IⅠ1１](?![IⅠ2２])|志賀本通\s*[IⅠ](?![IⅠ])|Grandole志賀本通I(?!I)",
            re.I,
        ),
        "grandole-i",
        "Grandole志賀本通I",
    ),
]

ROOM_RE = re.compile(r"(?<!\d)([12]0[1235])\s*号\s*室")
# High confidence — 成約・空室
VACANT_STRONG = re.compile(
    r"(退去|解約|空室に|空室と|空室が|空室出|退去予告|退去届|退去連絡|"
    r"再募集|募集を改めて再開|募集再開|募集開始のお願い|入居キャンセル)"
)
OCCUPIED_STRONG = re.compile(
    r"(入居決定|入居が決ま|決まりました|契約を締結|賃貸借契約を締結|"
    r"満室とな|満室になり|入居者様と賃貸借契約|募集終了|入居確定|"
    r"新規入居申込|新規入居のお申込み|新規入居のお申\s*込|入居申込|入居のお申し込み|"
    r"新規申込の保証会社審査が.*通りました)"
)
# 事後精算・原状回復の連絡（新規空室ではない）をガード
POST_MOVEOUT_SETTLEMENT_RE = re.compile(
    r"(解約[清精]算|退去[清精]算|未払い.*回収|退去者との折衝|原状回復工事.*完了済|"
    r"修繕確認とリフォーム現調|精算確定|敷金精算)"
)
NEW_VACANCY_SIGNALS = re.compile(
    r"(退去予告|退去届|退去連絡|退去の連絡が入|新たに退去|空室が出|空室となり|"
    r"再募集|募集を改めて再開|募集再開|募集開始のお願い|入居キャンセル)"
)
MOJIBAKE_RE = re.compile(r"Ã[£Â€\w]|Â[€\w]")
# Ambiguous
VACANT_WEAK = re.compile(r"空室|募集|内覧")
OCCUPIED_WEAK = re.compile(r"入居|申込|審査")

HEADING_RE = re.compile(
    r"^###\s+(\d{4})[/-](\d{1,2})[/-](\d{1,2})",
)
FILENAME_DATE_RE = re.compile(r"^(\d{2})(\d{2})(\d{2})_")
ROOM_WITH_BLDG_RE = re.compile(
    r"(?:【\s*Grandole志賀本通\s*(II|Ⅱ|I|Ⅰ)\s*】|"
    r"Grandole志賀本通\s*(II|Ⅱ|I|Ⅰ)|"
    r"(?<![A-Za-z])(II|Ⅱ|I|Ⅰ)\s*)"
    r"[^\n]{0,12}?"
    r"(?<!\d)([12]0[1235])\s*号\s*室",
    re.I,
)
RENT_LINE_RE = re.compile(r"・?\s*家賃[：:]\s*([\d,]+)\s*円")
MGMT_LINE_RE = re.compile(r"・?\s*管理費[：:]\s*([\d,]+)\s*円")
YEAR1_CAMPAIGN_RE = re.compile(
    r"1年間\s*[−\-－▲△]\s*([\d,]+)\s*円\s*[（(]\s*([\d,]+)\s*円|"
    r"キャンペーン価格[^\n]{0,40}?[（(]\s*([\d,]+)\s*円|"
    r"1年目[^\d]{0,12}([\d,]+)\s*円"
)
YEAR2_RE = re.compile(r"2年目以降[：:］\]]?\s*[^\d]{0,12}([\d,]+)\s*円")
BRACKET_PROP_ROOM_RE = re.compile(
    r"【\s*Grandole志賀本通\s*(II|Ⅱ|I|Ⅰ)[^\】]*】\s*([12]0[1235])\s*号\s*室",
    re.I,
)


def sb_client():
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    return create_client(url, key)


def load_seen() -> set[str]:
    if not STATE_PATH.is_file():
        return set()
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return set(data.get("seen") or [])
    except Exception:
        return set()


def save_seen(seen: set[str]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    items = sorted(seen)[-2000:]
    STATE_PATH.write_text(
        json.dumps(
            {"seen": items, "updated": datetime.now(tz=JST).isoformat()},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def detect_property(text: str) -> tuple[str, str] | None:
    for pat, pid, name in PROPERTY_PATTERNS:
        if pat.search(text):
            return pid, name
    try:
        from jarvis_rent_deposit_ingest import match_property  # noqa: PLC0415
    except Exception:
        return None
    pid = match_property(text)
    if pid == "caramel":
        return pid, pid
    return None


SUBJECT_PREFIX_RE = re.compile(r"^\s*(?:(?:re|fw|fwd)\s*[:：]\s*|【?返信】?\s*)+", re.I)


def normalize_subject(subject: str) -> str:
    """Re:/RE:/Fwd: を外し空白を詰める（返信ごとの重複登録を防ぐ）。"""
    s = SUBJECT_PREFIX_RE.sub("", subject or "")
    return re.sub(r"\s+", "", s)[:80]


# 「募集状況（審査中）」「申込が入った」は入居直前。空室にも入居確定にもしない
SCREENING_RE = re.compile(r"審査中|入居審査|申込(?:が|を)?(?:入|受け|いただ)|お申込み?(?:が|を)?(?:入|受け)")


def signal_dedupe_key(pid: str, room: str, event_type: str | None, subject: str) -> str:
    return f"{pid}|{room}|{event_type or 'amb'}|{normalize_subject(subject)}"


def _bldg_token_to_prop(token: str) -> tuple[str, str] | None:
    t = (token or "").strip().upper().replace("Ⅱ", "II").replace("Ⅰ", "I")
    if t in ("II", "2", "２"):
        return "grandole-ii", "Grandole志賀本通II"
    if t in ("I", "1", "１"):
        return "grandole-i", "Grandole志賀本通I"
    return None


def parse_yen(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        return float(str(raw).replace(",", ""))
    except ValueError:
        return None


def extract_rent_terms(text: str) -> dict[str, Any]:
    """募集条件ブロックから家賃・管理費・1年目/2年目を拾う。"""
    out: dict[str, Any] = {}
    m = RENT_LINE_RE.search(text)
    if m:
        out["rent_year2"] = parse_yen(m.group(1))
    m = MGMT_LINE_RE.search(text)
    if m:
        out["management_fee"] = parse_yen(m.group(1))
    m = YEAR2_RE.search(text)
    if m:
        out["rent_year2"] = parse_yen(m.group(1)) or out.get("rent_year2")
    m = YEAR1_CAMPAIGN_RE.search(text)
    if m:
        # g1=discount, g2=year1 from 1年間 -X円（Y円）
        # g3=year1 from キャンペーン価格…（Y円）
        # g4=year1 from 1年目…Y円
        if m.group(2):
            out["rent_year1"] = parse_yen(m.group(2))
            disc = parse_yen(m.group(1))
            if disc is not None:
                out["discount_yen"] = disc
        elif m.group(3):
            out["rent_year1"] = parse_yen(m.group(3))
        elif m.group(4):
            out["rent_year1"] = parse_yen(m.group(4))
    ry2 = out.get("rent_year2")
    ry1 = out.get("rent_year1")
    mgmt = out.get("management_fee")
    if ry2 is not None and ry1 is not None and out.get("discount_yen") is None:
        out["discount_yen"] = float(ry2) - float(ry1)
    if ry2 is not None:
        out["total_year2"] = float(ry2) + (float(mgmt) if mgmt is not None else 0.0)
    if ry1 is not None:
        out["total_year1"] = float(ry1) + (float(mgmt) if mgmt is not None else 0.0)
    return out


def extract_room_property_pairs(text: str) -> list[tuple[str, str, str]]:
    """(property_id, property_name, room) を件名・本文から抽出。"""
    pairs: list[tuple[str, str, str]] = []
    seen: set[str] = set()

    for m in BRACKET_PROP_ROOM_RE.finditer(text):
        prop = _bldg_token_to_prop(m.group(1))
        if not prop:
            continue
        room = m.group(2)
        key = f"{prop[0]}-{room}"
        if key not in seen:
            seen.add(key)
            pairs.append((prop[0], prop[1], room))

    for m in ROOM_WITH_BLDG_RE.finditer(text):
        token = m.group(1) or m.group(2) or m.group(3) or ""
        prop = _bldg_token_to_prop(token)
        if not prop:
            continue
        room = m.group(4)
        key = f"{prop[0]}-{room}"
        if key not in seen:
            seen.add(key)
            pairs.append((prop[0], prop[1], room))

    if pairs:
        return pairs

    prop = detect_property(text)
    rooms = list(dict.fromkeys(ROOM_RE.findall(text)))
    if prop and rooms:
        for room in rooms:
            pairs.append((prop[0], prop[1], room))
    return pairs


def classify_event(subject: str, body: str) -> tuple[str | None, str]:
    """returns (event_type|None, confidence strong|weak|none)"""
    blob = f"{subject}\n{body}"
    is_settlement = bool(POST_MOVEOUT_SETTLEMENT_RE.search(blob))
    has_new_vac = bool(NEW_VACANCY_SIGNALS.search(blob))

    if re.search(r"入居キャンセル|再募集|募集再開|募集を改めて再開", blob):
        if VACANT_STRONG.search(blob) or "募集" in blob:
            return "vacant", "strong"
    if OCCUPIED_STRONG.search(blob):
        if not (VACANT_STRONG.search(blob) and not is_settlement):
            return "occupied", "strong"
    if VACANT_STRONG.search(blob):
        if not is_settlement or has_new_vac:
            return "vacant", "strong"
    if is_settlement and not has_new_vac:
        return None, "none"
    has_o = bool(OCCUPIED_WEAK.search(blob))
    has_v = bool(VACANT_WEAK.search(blob))
    if has_o and not has_v:
        return "occupied", "weak"
    if has_v and not has_o:
        return "vacant", "weak"
    if has_o or has_v:
        return None, "weak"
    return None, "none"


def _room_context(blob: str, property_id: str, room: str) -> str:
    """号室周辺の文脈を切り出し（複数号室メールの誤分類防止）。"""
    short = "II" if property_id.endswith("ii") else "I"
    lines = blob.splitlines()
    subject = lines[0] if lines else ""
    subject_bits: list[str] = []
    for part in re.split(r"[／/]", subject):
        if room in part:
            subject_bits.append(part.strip())
    if not subject_bits and room in subject and subject.count("号室") <= 1:
        subject_bits.append(subject)

    snippets: list[str] = list(subject_bits)
    patterns = [
        rf".{{0,100}}{re.escape(room)}\s*号\s*室.{{0,160}}",
        rf".{{0,60}}{short}\s*{re.escape(room)}.{{0,100}}",
    ]
    body = "\n".join(lines[1:]) if len(lines) > 1 else ""
    for pat in patterns:
        for m in re.finditer(pat, body, flags=re.S):
            snippets.append(m.group(0))
    if not snippets:
        return blob
    return "\n".join(snippets[:8])


def classify_event_for_room(
    subject: str,
    body: str,
    property_id: str,
    room: str,
) -> tuple[str | None, str]:
    """号室単位の分類。混在件名（成約＋募集再開）に対応。"""
    blob = f"{subject}\n{body}"
    local = _room_context(blob, property_id, room)
    if SCREENING_RE.search(local) and not re.search(
        r"入居決定|入居確定|契約を締結|賃貸借契約を締結|審査.{0,6}通りました|入居キャンセル|退去", local
    ):
        return "applied", "strong"

    # 事後精算・原状回復の連絡（新規空室ではない）をガード
    is_settlement = bool(
        POST_MOVEOUT_SETTLEMENT_RE.search(local)
        or POST_MOVEOUT_SETTLEMENT_RE.search(subject)
    )
    has_new_vac = bool(
        NEW_VACANCY_SIGNALS.search(local)
        or NEW_VACANCY_SIGNALS.search(subject)
    )

    local_has_occ = bool(OCCUPIED_STRONG.search(local) or OCCUPIED_STRONG.search(subject))
    local_has_vac = bool(
        (VACANT_STRONG.search(local) or re.search(r"入居募集|募集のお願い|募集再開|再募集", local))
        and (not is_settlement or has_new_vac)
    )
    if local_has_occ and not local_has_vac:
        return "occupied", "strong"
    if local_has_vac and not local_has_occ:
        return "vacant", "strong"
    if local_has_occ and local_has_vac:
        # 同じ断片に両方あるときは「入居決定／決まり／申込」を優先、なければ募集
        if re.search(r"入居決定|決まりました|入居確定|募集終了|契約を締結|新規入居申込|入居のお申し込み", local):
            if not re.search(r"募集再開|再募集|入居募集のお願い", local):
                return "occupied", "strong"
        if re.search(r"募集再開|再募集|入居募集|募集のお願い", local):
            return "vacant", "strong"
        return "occupied", "strong"
    if is_settlement and not has_new_vac:
        return None, "none"
    return classify_event(subject, body)


def parse_md_blocks(path: Path, since: date) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    blocks: list[dict[str, Any]] = []
    current_date: date | None = None
    buf: list[str] = []
    subject = ""

    def flush() -> None:
        nonlocal buf, subject, current_date
        if current_date and current_date >= since and buf:
            body = "\n".join(buf)
            if not MOJIBAKE_RE.search(subject) and not MOJIBAKE_RE.search(body):
                blocks.append(
                    {
                        "date": current_date.isoformat(),
                        "subject": subject,
                        "body": body,
                    }
                )
        buf = []
        subject = ""

    for line in text.splitlines():
        hm = HEADING_RE.match(line.strip())
        if hm:
            flush()
            y, m, d = int(hm.group(1)), int(hm.group(2)), int(hm.group(3))
            try:
                current_date = date(y, m, d)
            except ValueError:
                current_date = None
            continue
        if line.startswith("**件名**") or line.startswith("**件名**:"):
            subject = re.sub(r"^\*\*件名\*\*\s*:?\s*", "", line).strip()
        buf.append(line)
    flush()
    return blocks


def parse_campaign_mail_file(path: Path, since: date) -> dict[str, Any] | None:
    """24_空室対策メール履歴 の 1ファイル＝1通（1行目＝件名）。"""
    if path.suffix.lower() != ".md" or path.name.startswith("."):
        return None
    if path.name in ("test.md", "Cursorチャット文例_メール送信.md"):
        return None
    if "Works" in path.name:
        return None
    fm = FILENAME_DATE_RE.match(path.name)
    if not fm:
        return None
    yy, mm, dd = int(fm.group(1)), int(fm.group(2)), int(fm.group(3))
    year = 2000 + yy
    try:
        occurred = date(year, mm, dd)
    except ValueError:
        return None
    if occurred < since:
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    subject = (lines[0] if lines else path.stem).strip()
    body = "\n".join(lines[1:]).strip() if len(lines) > 1 else text
    return {
        "date": occurred.isoformat(),
        "subject": subject,
        "body": body,
        "ref": path.name,
        "source_kind": "campaign_mail",
    }


def _append_memo_log(
    payload: dict[str, Any],
    *,
    text: str,
    at: str,
    source: str = "mail",
) -> dict[str, Any]:
    log = list(payload.get("memo_log") or [])
    if not isinstance(log, list):
        log = []
    clean = (text or "").strip()[:400]
    if not clean:
        return payload
    for item in log:
        if (
            isinstance(item, dict)
            and str(item.get("source")) == source
            and str(item.get("text") or "").strip() == clean
        ):
            return payload
    log.append({"at": at, "text": clean, "source": source})
    payload["memo_log"] = log[-80:]
    return payload


def scan(days: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    since = date.today() - timedelta(days=days)
    seen = load_seen()
    applied: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    run_keys: set[str] = set()

    # 1) パートナーやり取り（P付き正本・旧形式ディレクトリ互換）
    for folder in PARTNER_FOLDERS:
        d = resolve_existing_dir(ONEDRIVE_PARTNERS, folder)
        if d is None:
            for alias in folder_aliases(folder):
                cand = ONEDRIVE_PARTNERS / alias
                if cand.is_dir():
                    d = cand
                    break
        if d is None:
            continue
        md = d / "5.やり取り.md"
        for block in parse_md_blocks(md, since):
            blob = f"{block['subject']}\n{block['body']}"
            pairs = extract_room_property_pairs(blob)
            if not pairs:
                continue
            terms = extract_rent_terms(blob)
            for pid, pname, room in pairs:
                event_type, conf = classify_event_for_room(
                    block["subject"], block["body"], pid, room
                )
                if conf == "none":
                    continue
                key = signal_dedupe_key(pid, room, event_type, block["subject"])
                if key in seen or key in run_keys:
                    continue
                run_keys.add(key)
                item = {
                    "key": key,
                    "occurred_on": block["date"],
                    "event_type": event_type,
                    "property_id": pid,
                    "property_name": pname,
                    "room": room,
                    "source": "mail",
                    "ref": block["subject"][:200] or folder,
                    "note": f"{folder} conf={conf}",
                    "confidence": conf,
                    "partner_folder": folder,
                    "terms": terms,
                    "memo_text": (
                        f"{block['date']} {block['subject'][:120]}".strip()
                    ),
                }
                if conf == "strong" and event_type in ("vacant", "occupied", "applied"):
                    applied.append(item)
                else:
                    pending.append(item)

    # 2) 空室対策メール履歴（成約・再募集・条件変更）
    if CAMPAIGN_MAIL_DIR.is_dir():
        for path in sorted(CAMPAIGN_MAIL_DIR.glob("*.md")):
            block = parse_campaign_mail_file(path, since)
            if not block:
                continue
            blob = f"{block['subject']}\n{block['body']}"
            pairs = extract_room_property_pairs(blob)
            if not pairs:
                continue
            terms = extract_rent_terms(blob)
            for pid, pname, room in pairs:
                event_type, conf = classify_event_for_room(
                    block["subject"], block["body"], pid, room
                )
                terms_only = (
                    event_type is None
                    and conf in ("weak", "none")
                    and bool(terms.get("rent_year2") or terms.get("rent_year1"))
                )
                if conf == "none" and not terms_only:
                    continue
                et = event_type
                c = conf
                if terms_only:
                    et = None
                    c = "strong"
                key = "campaign|" + signal_dedupe_key(pid, room, et or "terms", block["subject"])
                if key in seen or key in run_keys:
                    continue
                run_keys.add(key)
                item = {
                    "key": key,
                    "occurred_on": block["date"],
                    "event_type": et,
                    "property_id": pid,
                    "property_name": pname,
                    "room": room,
                    "source": "campaign_mail",
                    "ref": block["subject"][:200] or block["ref"],
                    "note": f"24_空室対策メール履歴/{block['ref']} conf={c}",
                    "confidence": c,
                    "partner_folder": "24_空室対策メール履歴",
                    "terms": terms,
                    "memo_text": (
                        f"{block['date']} {block['subject'][:160]}".strip()
                    ),
                    "terms_only": terms_only,
                }
                if c == "strong" and (et in ("vacant", "occupied", "applied") or terms_only):
                    applied.append(item)
                else:
                    pending.append(item)

    return applied, pending


def apply_push(applied: list[dict[str, Any]], pending: list[dict[str, Any]]) -> None:
    sb = sb_client()
    now = datetime.now(tz=JST).isoformat()
    seen = load_seen()

    latest: dict[str, dict[str, Any]] = {}
    latest_terms: dict[str, dict[str, Any]] = {}
    for item in sorted(applied, key=lambda x: x["occurred_on"]):
        uid = f"{item['property_id']}-{item['room']}"
        if item.get("terms_only") or item.get("event_type") is None:
            if item.get("terms"):
                latest_terms[uid] = item
            continue
        latest[uid] = item
        if item.get("terms"):
            latest_terms[uid] = item

    touched = set(latest) | set(latest_terms)
    for uid in touched:
        item = latest.get(uid) or latest_terms.get(uid)
        if not item:
            continue
        status = item.get("event_type")
        terms = (latest_terms.get(uid) or item).get("terms") or {}
        memo_src = latest.get(uid) or latest_terms.get(uid) or item
        existing = (
            sb.table("property_units").select("*").eq("id", uid).limit(1).execute()
        )
        rows = existing.data or []
        short = "II" if item["property_id"].endswith("ii") else "I"
        if item["property_id"] == "caramel":
            short = "C"

        if rows:
            row = rows[0]
            payload = dict(row.get("payload") or {})
            payload["last_mail_ref"] = memo_src.get("ref")
            payload["last_mail_on"] = memo_src.get("occurred_on")
            if terms.get("management_fee") is not None:
                payload["management_fee"] = terms["management_fee"]
                payload["mgmt_fee"] = terms["management_fee"]
            for k in (
                "rent_year1",
                "rent_year2",
                "total_year1",
                "total_year2",
                "discount_yen",
            ):
                if terms.get(k) is not None:
                    payload[k] = terms[k]
            if (
                terms.get("rent_year2") is not None
                and terms.get("management_fee") is not None
            ):
                payload["total_rent"] = float(terms["rent_year2"]) + float(
                    terms["management_fee"]
                )
            elif terms.get("total_year2") is not None:
                payload["total_rent"] = terms["total_year2"]

            payload = _append_memo_log(
                payload,
                text=str(memo_src.get("memo_text") or memo_src.get("ref") or ""),
                at=now,
                source="mail",
            )
            update: dict[str, Any] = {
                "source": item.get("source") or "mail",
                "note": str(memo_src.get("memo_text") or memo_src.get("ref") or "")[
                    :500
                ],
                "updated_at": now,
                "payload": payload,
            }
            # status は送金明細（118 monthly）が正。メールでは変えない（予兆として signals へ）
            if terms.get("rent_year2") is not None:
                if status == "occupied" and terms.get("rent_year1") is not None:
                    update["rent"] = terms["rent_year1"]
                else:
                    update["rent"] = terms.get("rent_year1") or terms["rent_year2"]
            elif terms.get("rent_year1") is not None:
                update["rent"] = terms["rent_year1"]

            sb.table("property_units").update(update).eq("id", uid).execute()
        else:
            # 台帳に無い号室はメールからは作らない（号室の追加は家賃マップ／手動）
            seen.add(item["key"])
            continue

        # events は 118 monthly（送金明細）だけが書く（部屋×月で1件）。ここでは書かない
        seen.add(item["key"])
        if memo_src.get("key"):
            seen.add(memo_src["key"])

    for item in applied:
        seen.add(item["key"])

    signals = [
        {
            k: it.get(k)
            for k in ("occurred_on", "event_type", "property_id", "room", "ref", "confidence", "partner_folder", "key")
        }
        for it in applied
        if it.get("event_type") in ("vacant", "occupied", "applied")
    ]
    prev_signals: list[dict[str, Any]] = []
    try:
        r = sb.table("sync_meta").select("value").eq("key", "occupancy_mail_signals").limit(1).execute()
        if r.data:
            prev_signals = json.loads(r.data[0].get("value") or "[]")
    except Exception:
        prev_signals = []
    merged: dict[str, dict[str, Any]] = {str(x.get("key")): x for x in prev_signals if isinstance(x, dict)}
    for x in signals:
        merged[str(x.get("key"))] = x
    keep = sorted(merged.values(), key=lambda x: str(x.get("occurred_on") or ""))[-200:]
    sb.table("sync_meta").upsert(
        {"key": "occupancy_mail_signals", "value": json.dumps(keep, ensure_ascii=False), "updated_at": now}
    ).execute()

    write_occupancy_summary(sb, now)
    _write_mail_pending(sb, pending, now)
    save_seen(seen)


def write_occupancy_summary(sb: Any, now: str) -> dict[str, Any]:
    units = (sb.table("property_units").select("*").execute().data) or []
    total = len(units)
    occupied = sum(1 for u in units if u.get("status") == "occupied")
    vacant_labels = []
    by: dict[str, Any] = {}
    for u in units:
        pid = u["property_id"]
        b = by.setdefault(
            pid,
            {
                "property_id": pid,
                "property_name": u["property_name"],
                "total": 0,
                "occupied": 0,
                "vacant": 0,
                "vacant_rooms": [],
            },
        )
        b["total"] += 1
        short = (u.get("payload") or {}).get("short") or pid
        if u.get("status") == "vacant":
            b["vacant"] += 1
            b["vacant_rooms"].append(u["room"])
            vacant_labels.append(f"{short}-{u['room']}")
        else:
            b["occupied"] += 1
    summary = {
        "total": total,
        "occupied": occupied,
        "vacant": total - occupied,
        "rate_pct": round(100.0 * occupied / total, 1) if total else 0.0,
        "vacant_labels": vacant_labels,
        "by_property": [
            {**b, "rate_pct": round(100.0 * b["occupied"] / (b["total"] or 1), 1)}
            for b in by.values()
        ],
    }
    sb.table("sync_meta").upsert(
        {
            "key": "occupancy_summary",
            "value": json.dumps(summary, ensure_ascii=False),
            "updated_at": now,
        }
    ).execute()
    return summary


def _write_mail_pending(sb: Any, pending: list[dict[str, Any]], now: str) -> None:
    sb.table("sync_meta").upsert(
        {
            "key": "occupancy_mail_pending",
            "value": json.dumps(pending[:40], ensure_ascii=False),
            "updated_at": now,
        }
    ).execute()
    if pending:
        sb.table("sync_meta").upsert(
            {
                "key": "occupancy_mail_pending_count",
                "value": str(len(pending)),
                "updated_at": now,
            }
        ).execute()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=45)
    ap.add_argument("--push", action="store_true")
    args = ap.parse_args(argv)

    applied, pending = scan(args.days)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(
            {
                "updated": datetime.now(tz=JST).isoformat(),
                "applied": applied,
                "pending": pending,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"# applied={len(applied)} pending={len(pending)} → {OUT_PATH}")
    for a in applied[:12]:
        print(
            f"  - {a['occurred_on']} {a['property_id']}-{a['room']} "
            f"{a.get('event_type') or 'terms'} {a.get('ref','')[:60]}"
        )

    if args.push:
        apply_push(applied, pending)
        print("# pushed mail occupancy updates")

    print(
        json.dumps(
            {"applied": len(applied), "pending": len(pending)},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

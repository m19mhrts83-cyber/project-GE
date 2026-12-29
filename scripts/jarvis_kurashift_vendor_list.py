#!/usr/bin/env python3
"""地場不動産 — 業者開拓リストの取込・状態更新・Grok 日次探索用出力。

正本: Supabase kurashift_re_vendors（JARVIS_VENDOR_LEDGER_BACKEND=supabase）。
YAML 台帳は廃止（2026-12-09）。列の形は example/template を参照。

  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --summary
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --import-csv path/to/list.csv
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --next 3
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --batch-week --grok-kickoff
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --apply-marks grok_summary.txt
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --mark ID --status contacted --note "Web送信"
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --mark-alive ID --alive-status ok --alive-method phone --note "通電"
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --alive-queue --limit 2
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --grok-discovery-prompt
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --merge-append block.yaml
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_list.py --peer-add \\
    --name "株式会社…" --area "愛知県…" --reason "peer_referral:戸建良いと聞いた" --until 2026-08-31
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_personal_config import personal_value  # noqa: E402
from jarvis_vendor_url_lib import (  # noqa: E402
    domain_duplicate_ids,
    domain_key as _domain_key,
    normalize_vendor_urls,
    unwrap_redirect_url,
)
from jarvis_vendor_alive_lib import (  # noqa: E402
    ALIVE_STATUSES,
    build_alive_queue,
    effective_alive_status,
    ensure_alive_fields,
    is_alive_ok,
    mark_alive as mark_alive_fields,
)
LIST_PATH = REPO / "config" / "kurashift_re_vendor_list.yaml"
EXAMPLE_PATH = REPO / "config" / "kurashift_re_vendor_list.example.yaml"
TEMPLATE_CSV = REPO / "config" / "kurashift_re_vendor_list.template.csv"
GROK_APPEND_DOC = REPO / "config" / "grok_vendor_discovery_append.md"

STATUSES = frozenset(
    {"pending", "contacted", "replied", "skip", "discovered", "invalid"}
)

REGION_ORDER = {"chubu": 0, "shiga": 1, "list": 9, "peer": 0}

# 1日の上限は「送れた数」（skip・失敗は数えない）。Phase 2 は 12/16 オーナー決定「全担当合計6」に合わせて 6
PHASE_DAILY_LIMIT = {1: 3, 2: 6, 3: 10}
# 補欠（2026-12-18 4者協議の決まり1）: 1日に渡す候補は上限の2倍（上限6なら12社）。
# 送れた数が上限に届いたら止める。skip・失敗の分はキューの次の社（補欠）で埋める
DAILY_CANDIDATE_FACTOR = 2


def daily_candidate_limit(daily: int) -> int:
    """1日に試してよい候補の数（上限＋補欠）。"""
    return max(int(daily or 1), 1) * DAILY_CANDIDATE_FACTOR

# 仲間紹介など明示優先。未設定・期限切れは DEFAULT。
DEFAULT_PRIORITY = 100
PEER_PRIORITY = 0

JARVIS_PRIVATE = REPO / ".env.jarvis_private"


def outreach_from_default() -> str:
    """業者開拓の送信元メール（差し替え: config/personal.example.env の GMAIL_ESTATE_EMAIL）。"""
    return personal_value("GMAIL_ESTATE_EMAIL")

# id・note は引用符つきでも受ける（"…" '…' “…” ‘…’ 「…」 『…』）。外す処理は _strip_quotes。
_QUOTED = (
    r'"{2,3}[^"]+"{2,3}'  # 二重・三重に付いた引用符
    r'|"(?:[^"\\]|\\.)*"'
    r"|'[^']*'"
    r"|“[^”]*”"
    r"|‘[^’]*’"
    r"|「[^」]*」"
    r"|『[^』]*』"
)
MARK_CMD_RE = re.compile(
    rf"--mark\s+(?P<id>{_QUOTED}|[^\s]+)\s+--status\s+(?P<status>[^\s]+)"
    rf"(?:\s+--note\s+(?P<note_q>{_QUOTED})|"
    r"\s+--note\s+(?P<note_sq>[^\s]+))?",
    re.I,
)
_QUOTE_PAIRS = {'"': '"', "'": "'", "“": "”", "‘": "’", "「": "」", "『": "』", "`": "`", "”": "”"}
_QUOTE_CHARS = "\"'“”‘’「」『』`"
# ひな形の書き残し（{上のid}・<id>・[id] など）。台帳の id は英数・ハイフン・社名で、括弧では囲まない
_PLACEHOLDER_ID_RE = re.compile(r"[{}｛｝<>＜＞]|^\[.*\]$|^【.*】$")
_PLACEHOLDER_ID_WORDS = {"id", "vendor_id", "上のid", "業者id", "xxx", "...", "…"}

DISCOVERED_URL_RE = re.compile(
    r"discovered_url:\s*(https?://[^\s|\"'<>]+)",
    re.I,
)

CHAIN_PATTERNS: tuple[tuple[str, str], ...] = (
    ("daikyo-anabuki", r"大京穴吹|daikyo[\-\.]?anabuki"),
    ("pitathouse", r"ピタット|PITATHOUSE|pitathouse"),
    ("century21", r"センチュリー\s*21|CENTURY\s*21"),
    ("tokyu-livable", r"東急リバブル|livable"),
    ("sumitomo-fudosan", r"住友不動産"),
    ("mitsui-rehouse", r"三井のリハウス|リハウス"),
    ("suumo", r"スーモ|SUUMO"),
    ("athome", r"アットホーム|athome"),
    ("o-uccino", r"オウチーノ|ouchi"),
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def today_jst() -> str:
    """業務日（contacted_at 等）。UTC 日付だと JST 0時台に前日になり stall の contacted_today がずれる。"""
    return datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()


def slug_id(name: str, area: str = "") -> str:
    base = f"{name}-{area}".strip().lower()
    base = re.sub(r"\s+", "-", base)
    base = re.sub(r"[^a-z0-9\-ぁ-んァ-ヶ一-龥]", "", base)
    if len(base) >= 8:
        return base[:48]
    h = hashlib.sha256(base.encode()).hexdigest()[:8]
    return f"v-{h}"


_DEFAULT_LIST_PATH = LIST_PATH
LEDGER_KIND = "re"


def ledger_db_mode(path: Path | None = None) -> bool:
    """Supabase の業者表を正本として読む・書くか（段階2）。

    JARVIS_VENDOR_LEDGER_BACKEND=supabase の時だけ。path 指定や LIST_PATH の差し替え
    （テスト・取込の一時ファイル）は常に YAML。
    """
    from jarvis_vendor_ledger_store import db_enabled

    return path is None and LIST_PATH == _DEFAULT_LIST_PATH and db_enabled()


def ledger_available(path: Path | None = None) -> bool:
    """台帳が読める状態か（DB 正本なら常に True、YAML ならファイルの有無）。"""
    return ledger_db_mode(path) or (path or LIST_PATH).is_file()


def load_list(path: Path | None = None) -> dict[str, Any]:
    if ledger_db_mode(path):
        from jarvis_vendor_ledger_store import load

        return load(LEDGER_KIND)
    p = path or LIST_PATH
    if not p.is_file():
        if EXAMPLE_PATH.is_file():
            data = yaml.safe_load(EXAMPLE_PATH.read_text(encoding="utf-8")) or {}
            data.setdefault("settings", {})
            data.setdefault("vendors", [])
            return data
        return {"settings": {}, "vendors": []}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {"settings": {}, "vendors": []}


def save_list(data: dict[str, Any], path: Path | None = None) -> None:
    if ledger_db_mode(path):
        from jarvis_vendor_ledger_store import save

        save(LEDGER_KIND, data)
        return
    if path is None and LIST_PATH == _DEFAULT_LIST_PATH and not LIST_PATH.is_file():
        # YAML 台帳は廃止（2026-12-09）。env 無しで見本から作り直すと、表と別の台帳ができる
        raise RuntimeError(
            "地場業者の台帳は Supabase が正本。JARVIS_VENDOR_LEDGER_BACKEND=supabase "
            "（.env.jarvis_private）を読み込んでから実行する"
        )
    p = path or LIST_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def vendor_index(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for v in data.get("vendors") or []:
        if isinstance(v, dict) and v.get("id"):
            out[str(v["id"])] = v
    return out


def row_to_vendor(row: dict[str, str], *, source: str = "import") -> dict[str, Any]:
    name = (row.get("name") or "").strip()
    area = (row.get("area") or "").strip()
    vid = (row.get("id") or "").strip() or slug_id(name, area)
    status = (row.get("status") or "pending").strip() or "pending"
    if status not in STATUSES:
        status = "pending"
    return {
        "id": vid,
        "name": name,
        "area": area,
        "prefecture": (row.get("prefecture") or "").strip(),
        "city": (row.get("city") or "").strip(),
        "url": (row.get("url") or "").strip(),
        "contact_url": (row.get("contact_url") or row.get("contact") or "").strip(),
        "channel": (row.get("channel") or "web_form").strip() or "web_form",
        "contact_email": (row.get("contact_email") or row.get("email") or "").strip(),
        "phone": (row.get("phone") or "").strip(),
        "status": status,
        "source": (row.get("source") or source).strip() or source,
        "notes": (row.get("notes") or "").strip(),
        "discovered_at": (row.get("discovered_at") or "").strip(),
        "contacted_at": (row.get("contacted_at") or "").strip(),
        "replied_at": (row.get("replied_at") or "").strip(),
        "last_result": (row.get("last_result") or "").strip(),
        "alive_checked_at": (row.get("alive_checked_at") or "").strip(),
        "alive_status": (row.get("alive_status") or "unknown").strip() or "unknown",
        "alive_method": (row.get("alive_method") or "").strip(),
        "alive_note": (row.get("alive_note") or "").strip(),
        "alive_due_days": int(row.get("alive_due_days") or 180),
        "priority": _parse_priority_raw(row.get("priority")),
        "priority_reason": (row.get("priority_reason") or "").strip(),
        "priority_until": (row.get("priority_until") or "").strip(),
    }


def _parse_priority_raw(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def effective_priority(v: dict[str, Any], *, today: date | None = None) -> int:
    """ソート用。priority_until 経過後は通常優先度に戻す。"""
    today = today or date.today()
    until = str(v.get("priority_until") or "").strip()
    if until:
        try:
            if date.fromisoformat(until[:10]) < today:
                return DEFAULT_PRIORITY
        except ValueError:
            pass
    parsed = _parse_priority_raw(v.get("priority"))
    if parsed is None:
        return DEFAULT_PRIORITY
    return parsed


def peer_vendor_id(name: str, area: str = "", *, on: date | None = None) -> str:
    d = (on or date.today()).isoformat().replace("-", "")
    # マーク・JSON用に ASCII 寄りにする（日本語のみなら hash）
    ascii_name = re.sub(r"[^a-z0-9]+", "-", name.lower())
    ascii_name = re.sub(r"^(株式会社|有限会社|合同会社)+", "", ascii_name)
    ascii_name = ascii_name.strip("-")
    if len(ascii_name) < 3:
        ascii_name = hashlib.sha256(f"{name}-{area}".encode()).hexdigest()[:10]
    return f"peer-{d}-{ascii_name}"[:56]


def _prefecture_label(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.endswith("県"):
        return s
    return f"{s}県"


def _excel_cell_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    return str(val).strip()


def _cell_idx(row: tuple[Any, ...], idx: int) -> str:
    if idx < 0 or idx >= len(row):
        return ""
    return _excel_cell_str(row[idx])


def _region_from_path(path: Path) -> tuple[str, str]:
    s = path.as_posix()
    if "滋賀" in s:
        return "shiga", "kamiooya_滋賀"
    if "中部" in s or "東海" in s:
        return "chubu", "kamiooya_中部東海"
    return "list", "kamiooya_import"


def _detect_xlsx_format(headers: tuple[Any, ...]) -> str:
    form_cols = [
        i for i, h in enumerate(headers) if h and "問い合わせフォーム" in str(h)
    ]
    if len(form_cols) >= 2:
        return "shiga_ops"
    return "standard"


def import_kamiooya_xlsx(path: Path, *, dry_run: bool, merge: bool = False) -> dict[str, Any]:
    """神大家「地場不動産業者一覧」Excel を取込（中部東海 / 滋賀 等）。"""
    try:
        import openpyxl
    except ImportError as exc:
        raise SystemExit("openpyxl required for --import-xlsx") from exc

    list_region, source_tag = _region_from_path(path)
    id_width = 4 if list_region == "shiga" else 3

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    header_idx = None
    headers: tuple[Any, ...] = ()
    for i, row in enumerate(rows):
        if row and row[0] == "No.":
            header_idx = i
            headers = row
            break
    if header_idx is None:
        return {"ok": False, "error": "header row (No.) not found"}

    xlsx_format = _detect_xlsx_format(headers)

    data = load_list()
    settings = data.setdefault("settings", {})
    if not merge:
        data["vendors"] = []
    settings.setdefault("daily_outreach_limit", 3)
    settings.setdefault("daily_discovery_limit", 5)
    sources = settings.get("source_xlsx") or []
    if isinstance(sources, str):
        sources = [sources]
    if str(path) not in sources:
        sources.append(str(path))
    settings["source_xlsx"] = sources
    settings["imported_at"] = now_iso()[:10]
    settings["outreach_from"] = outreach_from_default()
    settings["outreach_identity"] = "personal"
    settings["outreach_note"] = (
        "送信は松野個人・松野エステイト（matsuno.estate）。"
        "滋賀リストの運営問合済みは参考のみ。個人として改めて問合せする。"
    )
    areas = set(settings.get("target_areas") or [])
    areas.update(["愛知県", "岐阜県", "静岡県", "三重県", "滋賀県"])
    settings["target_areas"] = sorted(areas)

    by_id = vendor_index(data)
    added = updated = skipped = 0

    for row in rows[header_idx + 1 :]:
        if not row or not row[0]:
            continue
        no_raw = _cell_idx(row, 0)
        if no_raw == "記入例" or not no_raw.isdigit():
            continue

        name = _cell_idx(row, 4)
        if not name:
            skipped += 1
            continue

        pref = _prefecture_label(_cell_idx(row, 1))
        city = _cell_idx(row, 2)
        station = _cell_idx(row, 3)
        prop_area = _cell_idx(row, 5)
        url = _cell_idx(row, 6)
        if url and not url.startswith("http"):
            url = ""

        remark = _cell_idx(row, 9 if xlsx_format == "shiga_ops" else 7)
        mail = _cell_idx(row, 17 if xlsx_format == "shiga_ops" else 15)
        tel = _cell_idx(row, 18 if xlsx_format == "shiga_ops" else 16)

        form_has = ""
        ops_contacted_at = ""
        status = "pending"
        form_note = ""

        if xlsx_format == "shiga_ops":
            raw_form7 = row[7] if len(row) > 7 else None
            form_has = _cell_idx(row, 16)
            if isinstance(raw_form7, datetime):
                # 運営作業の問合日。個人（オーナー・estate）未送信のため status は pending のまま
                ops_contacted_at = raw_form7.strftime("%Y-%m-%d")
                form_note = f"運営問合済(参考):{ops_contacted_at}"
            elif raw_form7 is not None:
                s7 = _excel_cell_str(raw_form7)
                if s7 and s7 not in ("なし", ""):
                    form_note = f"問合せ欄7:{s7}"
        else:
            form_has = _cell_idx(row, 14)

        if form_has == "有り":
            channel = "web_form"
            contact_url = url
        elif mail:
            channel = "email"
            contact_url = ""
        elif tel:
            channel = "phone"
            contact_url = ""
        else:
            channel = "web_form"
            contact_url = ""

        area_parts = [p for p in (pref, city) if p]
        area = "".join(area_parts) if area_parts else prop_area or pref

        note_bits: list[str] = []
        if station:
            note_bits.append(f"最寄: {station}")
        if prop_area:
            note_bits.append(f"物件エリア: {prop_area}")
        if remark:
            note_bits.append(remark)
        if form_note:
            note_bits.append(form_note)
        for label, idx in (
            ("Line/メルマガ", 11),
            ("会員登録", 12),
            ("売却査定", 10),
            ("問合せフォーム", 16 if xlsx_format == "shiga_ops" else 14),
            ("HP", 15),
        ):
            v = _cell_idx(row, idx)
            if v and v not in ("なし", " "):
                note_bits.append(f"{label}:{v}")

        reg_memo = _cell_idx(row, 20)
        if reg_memo:
            note_bits.append(f"作業メモ:{reg_memo}")

        reply_greet = _cell_idx(row, 21)
        reply_prop = _cell_idx(row, 22)
        if reply_prop:
            status = "replied"
        elif reply_greet and status == "pending":
            status = "contacted"

        vid = f"{list_region}-{int(no_raw):0{id_width}d}"

        vendor = {
            "id": vid,
            "name": name,
            "area": area,
            "prefecture": pref,
            "city": city,
            "url": url,
            "contact_url": contact_url if form_has == "有り" and url else "",
            "channel": channel,
            "contact_email": mail,
            "phone": tel,
            "status": status,
            "source": source_tag,
            "notes": " / ".join(note_bits),
            "discovered_at": now_iso()[:10],
            "list_no": int(no_raw),
            "list_region": list_region,
        }
        if ops_contacted_at:
            vendor["ops_contacted_at"] = ops_contacted_at

        existing = by_id.get(vid)
        if existing:
            for k, val in vendor.items():
                if k == "id":
                    continue
                if val or k in ("status", "contacted_at", "ops_contacted_at"):
                    existing[k] = val
            if ops_contacted_at:
                existing["status"] = "pending"
                existing.pop("contacted_at", None)
            updated += 1
        else:
            data.setdefault("vendors", []).append(vendor)
            by_id[vid] = vendor
            added += 1

    if not dry_run:
        save_list(data)

    return {
        "ok": True,
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "total": len(data.get("vendors") or []),
        "path": str(LIST_PATH),
        "source": str(path),
        "list_region": list_region,
        "merge": merge,
        "dry_run": dry_run,
    }


def import_csv(path: Path, *, dry_run: bool) -> dict[str, Any]:
    data = load_list()
    by_id = vendor_index(data)
    added = updated = skipped = 0
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = (row.get("name") or "").strip()
            if not name or name.startswith("（例）"):
                skipped += 1
                continue
            v = row_to_vendor(row, source="import_csv")
            if not v["name"]:
                skipped += 1
                continue
            existing = by_id.get(v["id"])
            if existing:
                for k, val in v.items():
                    if val and k not in ("id",):
                        existing[k] = val
                updated += 1
            else:
                v.setdefault("discovered_at", now_iso()[:10])
                data.setdefault("vendors", []).append(v)
                by_id[v["id"]] = v
                added += 1
    if not dry_run:
        save_list(data)
    return {
        "ok": True,
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "total": len(data.get("vendors") or []),
        "path": str(LIST_PATH),
        "dry_run": dry_run,
    }


def merge_vendors(new_vendors: list[dict[str, Any]], *, dry_run: bool) -> dict[str, Any]:
    data = load_list()
    by_id = vendor_index(data)
    added = updated = 0
    for raw in new_vendors:
        if not isinstance(raw, dict):
            continue
        v = row_to_vendor({k: str(val or "") for k, val in raw.items()}, source="grok_discovery")
        if not v["name"]:
            continue
        existing = by_id.get(v["id"])
        if existing:
            for k, val in v.items():
                if k == "id":
                    continue
                # priority=0 を落とさない
                if val or val == 0 or k in ("priority", "priority_reason", "priority_until"):
                    if val is None and k == "priority":
                        continue
                    existing[k] = val
            updated += 1
        else:
            v.setdefault("discovered_at", now_iso()[:10])
            v.setdefault("status", "discovered")
            # None の priority キーは書かない
            if v.get("priority") is None:
                v.pop("priority", None)
            data.setdefault("vendors", []).append(v)
            by_id[v["id"]] = v
            added += 1
    if not dry_run:
        save_list(data)
    return {"ok": True, "added": added, "updated": updated, "dry_run": dry_run}


DISCOVERY_BLOCK_MARKER_RE = re.compile(
    r"📎\s*Jarvis\s*用[（(]探索追記[）)]",
    re.IGNORECASE,
)


def parse_discovery_yaml_from_text(text: str) -> list[dict[str, Any]]:
    """部長日報・Grok 出力から vendors: YAML を抽出。"""
    chunks: list[str] = []
    for m in re.finditer(r"```(?:yaml|yml)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE):
        chunks.append(m.group(1))
    marker = DISCOVERY_BLOCK_MARKER_RE.search(text or "")
    if marker:
        tail = text[marker.end() :]
        tail = re.split(r"\n📎", tail, maxsplit=1)[0]
        chunks.append(tail)
    vendors: list[dict[str, Any]] = []
    for raw in chunks:
        block = (raw or "").strip()
        if not block or "vendors:" not in block:
            continue
        try:
            parsed = yaml.safe_load(block)
        except Exception:
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("vendors"), list):
            vendors.extend(v for v in parsed["vendors"] if isinstance(v, dict))
        elif isinstance(parsed, list):
            vendors.extend(v for v in parsed if isinstance(v, dict))
    return vendors


def merge_vendors_from_text(text: str, *, dry_run: bool) -> dict[str, Any]:
    vendors = parse_discovery_yaml_from_text(text)
    if not vendors:
        return {
            "ok": True,
            "skipped": "no discovery yaml",
            "parsed": 0,
            "added": 0,
            "updated": 0,
            "dry_run": dry_run,
        }
    out = merge_vendors(vendors, dry_run=dry_run)
    out["parsed"] = len(vendors)
    return out


def summary(data: dict[str, Any] | None = None) -> dict[str, Any]:
    data = data or load_list()
    counts: dict[str, int] = {}
    for v in data.get("vendors") or []:
        st = str(v.get("status") or "pending")
        counts[st] = counts.get(st, 0) + 1
    settings = data.get("settings") or {}
    ops_ref = sum(
        1 for v in (data.get("vendors") or []) if v.get("ops_contacted_at")
    )
    return {
        "ok": True,
        "path": str(LIST_PATH),
        "exists": LIST_PATH.is_file(),
        "total": len(data.get("vendors") or []),
        "by_status": counts,
        "ops_contacted_reference": ops_ref,
        "outreach_from": settings.get("outreach_from", outreach_from_default()),
        "daily_outreach_limit": settings.get("daily_outreach_limit", 3),
        "daily_discovery_limit": settings.get("daily_discovery_limit", 5),
        "target_areas": settings.get("target_areas") or [],
    }


def vendor_email(v: dict[str, Any]) -> str:
    return str(v.get("contact_email") or v.get("email") or "").strip()


def effective_channel(v: dict[str, Any]) -> str:
    """送り手に渡す経路（読み側の扱い・台帳は書き換えない）。

    電話の道はやめた（2026-12-23 松野さん決定）。channel=phone の社は、メールの宛先があれば
    email、無ければ ""（skip 扱い。束に入れず次の社で埋める）。
    """
    ch = str(v.get("channel") or "")
    if ch == "phone":
        return "email" if vendor_email(v) else ""
    return ch


def _with_effective_channel(v: dict[str, Any]) -> dict[str, Any]:
    """送り手に渡す行の channel を effective_channel にそろえる（電話＋メール宛先 → email）。"""
    ch = effective_channel(v)
    if ch and ch != str(v.get("channel") or ""):
        v = dict(v)
        v["channel"] = ch
    return v


def is_phone_only(v: dict[str, Any]) -> bool:
    """channel=phone でメールの宛先が無い社（電話の道をやめたので skip 扱い）。"""
    return str(v.get("channel") or "") == "phone" and not vendor_email(v)


def next_pending(
    *,
    limit: int,
    statuses: tuple[str, ...] = ("pending", "discovered"),
    include_phone_only: bool = False,
) -> list[dict[str, Any]]:
    """未送信の候補。電話だけの社（メールの宛先なし）は既定で除く（2026-12-23 電話の道をやめた）。"""
    data = load_list()
    out: list[dict[str, Any]] = []
    for v in data.get("vendors") or []:
        st = str(v.get("status") or "pending")
        if st in statuses and v.get("name"):
            if not include_phone_only and is_phone_only(v):
                continue
            out.append(v)
    today = date.today()
    out.sort(
        key=lambda x: (
            effective_priority(x, today=today),
            REGION_ORDER.get(x.get("list_region") or "chubu", 9),
            int(x.get("list_no") or 99999),
            x.get("name") or "",
        )
    )
    return out[:limit]


def peer_add_vendor(
    *,
    name: str,
    area: str = "",
    prefecture: str = "",
    city: str = "",
    url: str = "",
    contact_url: str = "",
    contact_email: str = "",
    phone: str = "",
    reason: str = "",
    until: str = "",
    notes: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """仲間紹介などを priority=0 でリスト先頭に差し込む。"""
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "name required"}
    area = (area or "").strip()
    prefecture = (prefecture or "").strip()
    city = (city or "").strip()
    if not area and (prefecture or city):
        area = f"{prefecture}{city}"
    until_s = (until or "").strip()
    if not until_s:
        until_s = (date.today() + timedelta(days=7)).isoformat()
    else:
        try:
            until_s = date.fromisoformat(until_s[:10]).isoformat()
        except ValueError:
            return {"ok": False, "error": f"invalid --until: {until}"}
    reason_s = (reason or "").strip() or "peer_referral"
    if not reason_s.startswith("peer_referral"):
        reason_s = f"peer_referral:{reason_s}"

    data = load_list()
    by_id = vendor_index(data)
    vid = peer_vendor_id(name, area)
    # 同名+area が既にあればその id を優先更新（二重投入防止）
    for existing in data.get("vendors") or []:
        if not isinstance(existing, dict):
            continue
        if (existing.get("name") or "").strip() == name and (
            (existing.get("area") or "").strip() == area or not area
        ):
            vid = str(existing.get("id") or vid)
            break

    vendor: dict[str, Any] = {
        "id": vid,
        "name": name,
        "area": area,
        "prefecture": prefecture,
        "city": city,
        "url": (url or "").strip(),
        "contact_url": (contact_url or "").strip(),
        "channel": "web_form",
        "contact_email": (contact_email or "").strip(),
        "phone": (phone or "").strip(),
        "status": "discovered",
        "source": "peer_referral",
        "notes": (notes or "").strip()
        or "仲間紹介。デイリー先頭枠（Phase上限内）。",
        "discovered_at": now_iso()[:10],
        "contacted_at": "",
        "replied_at": "",
        "last_result": "",
        "priority": PEER_PRIORITY,
        "priority_reason": reason_s,
        "priority_until": until_s,
        "list_region": "peer",
        "alive_status": "unknown",
        "alive_due_days": 180,
    }
    ensure_alive_fields(vendor, kind="re")

    existing = by_id.get(vid)
    action = "updated" if existing else "added"
    if existing:
        st = str(existing.get("status") or "")
        if st in {"contacted", "replied"}:
            return {
                "ok": False,
                "error": f"already {st}: {vid}",
                "id": vid,
                "name": name,
            }
        for k, val in vendor.items():
            if k == "id":
                continue
            if val or k in ("priority", "priority_reason", "priority_until", "source", "status"):
                existing[k] = val
        vendor = existing
    else:
        data.setdefault("vendors", []).append(vendor)

    if not dry_run:
        save_list(data)

    return {
        "ok": True,
        "action": action,
        "id": vid,
        "name": name,
        "priority": PEER_PRIORITY,
        "priority_reason": reason_s,
        "priority_until": until_s,
        "path": str(LIST_PATH),
        "dry_run": dry_run,
        "vendor": enrich_vendor(vendor),
    }


def outreach_route_key(v: dict[str, Any]) -> str:
    cu = unwrap_redirect_url(str(v.get("contact_url") or v.get("url") or ""))
    if not cu:
        return ""
    try:
        p = urlparse(cu)
        host = p.netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        path = (p.path or "/").rstrip("/") or "/"
        return f"route:{host}{path}"
    except Exception:
        return ""


def vendor_has_url(v: dict[str, Any]) -> bool:
    return bool(str(v.get("contact_url") or "").strip() or str(v.get("url") or "").strip())


def discovery_query(v: dict[str, Any]) -> str:
    name = str(v.get("name") or "").strip()
    pref = str(v.get("prefecture") or "").strip()
    city = str(v.get("city") or "").strip()
    area = str(v.get("area") or "").strip()
    loc = area or f"{pref}{city}"
    return f"{name} {loc} 不動産 公式 問い合わせ"


def infer_group_key(v: dict[str, Any]) -> str:
    explicit = str(v.get("group_key") or v.get("chain_id") or "").strip()
    if explicit:
        return explicit
    name = str(v.get("name") or "")
    for key, pat in CHAIN_PATTERNS:
        if re.search(pat, name, re.I):
            return key
    contact = str(v.get("contact_url") or v.get("url") or "")
    dom = _domain_key(contact)
    if dom:
        return f"domain:{dom}"
    return f"standalone:{v.get('id') or slug_id(name, str(v.get('area') or ''))}"


def enrich_vendor(v: dict[str, Any]) -> dict[str, Any]:
    out = normalize_vendor_urls(v)
    out["group_key"] = infer_group_key(v)
    out["outreach_route_key"] = outreach_route_key(v)
    out["priority"] = _parse_priority_raw(v.get("priority"))
    out["priority_effective"] = effective_priority(v)
    out["priority_reason"] = str(v.get("priority_reason") or "")
    out["priority_until"] = str(v.get("priority_until") or "")
    out["priority_active"] = out["priority_effective"] < DEFAULT_PRIORITY
    if not vendor_has_url(v):
        out["needs_url_discovery"] = True
        out["discovery_query"] = discovery_query(v)
    else:
        out["needs_url_discovery"] = False
    return out


def load_form_contact() -> dict[str, str] | None:
    if not JARVIS_PRIVATE.is_file():
        return None
    vals: dict[str, str] = {}
    for line in JARVIS_PRIVATE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, rest = line.partition("=")
        vals[k.strip()] = rest.strip().strip('"').strip("'")
    name = vals.get("PERSONAL_NAME", "")
    if not name:
        return None
    family = vals.get("PERSONAL_NAME_KANA_FAMILY", "")
    given = vals.get("PERSONAL_NAME_KANA_GIVEN", "")
    return {
        "name": name,
        "name_kana": f"{family}{given}",
        "email": vals.get("GMAIL_ESTATE_EMAIL") or outreach_from_default(),
        "phone": vals.get("PERSONAL_PHONE", ""),
        "postal_code": vals.get("HOME_POSTAL_CODE", ""),
        "address": vals.get("HOME_ADDRESS", ""),
    }


def outreach_phase_settings(settings: dict[str, Any]) -> tuple[int, int]:
    phase = int(settings.get("outreach_phase") or 1)
    if phase not in PHASE_DAILY_LIMIT:
        phase = 1
    daily = int(settings.get("daily_outreach_limit") or PHASE_DAILY_LIMIT[phase])
    cap = PHASE_DAILY_LIMIT[phase]
    if daily > cap:
        daily = cap
    if daily < 1:
        daily = cap
    return phase, daily


def discovery_daily_limit(settings: dict[str, Any]) -> int:
    phase, _ = outreach_phase_settings(settings)
    phase_cap = 3 if phase == 1 else 5
    limit = int(settings.get("daily_discovery_limit") or phase_cap)
    if limit > phase_cap:
        limit = phase_cap
    if limit < 1:
        limit = phase_cap
    return limit


def contacted_snapshot(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    contacted: list[dict[str, Any]] = []
    routes: set[str] = set()
    brands: set[str] = set()
    for v in data.get("vendors") or []:
        if not isinstance(v, dict) or not v.get("id"):
            continue
        st = str(v.get("status") or "")
        if st not in {"contacted", "replied"} and not (v.get("contacted_at") or "").strip():
            continue
        gk = infer_group_key(v)
        rk = outreach_route_key(v)
        cu = unwrap_redirect_url(str(v.get("contact_url") or v.get("url") or ""))
        contacted.append(
            {
                "id": str(v["id"]),
                "name": str(v.get("name") or ""),
                "status": st,
                "group_key": gk,
                "outreach_route_key": rk,
                "contact_url": cu,
                "contacted_at": str(v.get("contacted_at") or ""),
            }
        )
        if rk:
            routes.add(rk)
        brands.add(gk)
    contacted.sort(key=lambda x: x.get("id") or "")
    return contacted, sorted(routes), sorted(brands)


def iso_week_id(d: date | None = None) -> str:
    d = d or date.today()
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _form_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """フォーム URL のある行を先に、メールだけの行を後ろへ（順序は保つ）。

    電話だけの社は next_pending の段階で候補から外れている（2026-12-23 電話の道をやめた）。
    """
    def is_form(v: dict[str, Any]) -> bool:
        return str(v.get("channel") or "web_form") == "web_form" and bool(
            str(v.get("contact_url") or v.get("url") or "").strip()
        )

    return [v for v in rows if is_form(v)] + [v for v in rows if not is_form(v)]


def build_batch_week_payload(
    *,
    batch_days: int = 7,
    outreach_phase: int | None = None,
    exclude_ids: set[str] | frozenset[str] | None = None,
    batch_id: str | None = None,
    prefer_ids: set[str] | frozenset[str] | None = None,
    first_ids: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """exclude_ids: 保留中の社（2回渡して mark が無い社。stall runner の no_reoffer_ids）。

    prefer_ids: 前に渡したが送られていない社（--mark なし）。候補に戻し、フォーム先頭の順は
    保ったまま先頭に置く（最後に渡してから24時間で保留になるため、先に送ってもらう）。
    2026-12-13 まで「過去28日に渡した社」を一律に外していて、送られずに戻った社まで外れ
    追加バッチ（-r2）の候補が痩せていた。送った社は台帳の status が変わるので候補に出ない。
    first_ids: 送り手かオーナーが「送って」と答えた保留の社（2026-12-18 決まり2）。順番どおり先頭に置く。
    """
    data = load_list()
    settings = data.get("settings") or {}
    phase, daily_limit = outreach_phase_settings(settings)
    if outreach_phase is not None:
        phase = outreach_phase
        daily_limit = PHASE_DAILY_LIMIT.get(phase, 3)
    # 補欠つき: 送れた数が daily_limit に届くまで次の社へ進めるよう、1日分の候補を上限の2倍で積む
    daily_candidates = daily_candidate_limit(daily_limit)
    queue_size = batch_days * daily_candidates
    excl = set(exclude_ids or ())
    suspects = domain_duplicate_ids(data.get("vendors") or [])
    excl |= suspects
    first = [i for i in (first_ids or ()) if i and i not in excl]
    pref = set(prefer_ids or ()) - excl - set(first)
    rows = [
        v
        for v in next_pending(limit=queue_size * 4 + len(excl) + len(pref) + len(first))
        if str(v.get("id") or "") not in excl
    ]
    head: list[dict[str, Any]] = []
    if first:
        # 「送って」と答えた社（保留の出口）はフォームかどうかに関係なく先頭に置く
        by_id = {str(v.get("id") or ""): v for v in rows}
        head = [by_id[i] for i in first if i in by_id]
        rows = [v for v in rows if str(v.get("id") or "") not in set(first)]
    if pref:
        rows = [v for v in rows if str(v.get("id") or "") in pref] + [
            v for v in rows if str(v.get("id") or "") not in pref
        ]
    pending = [_with_effective_channel(enrich_vendor(v)) for v in (head + _form_first(rows))[:queue_size]]
    contacted_vendors, routes_contacted, group_contacted = contacted_snapshot(data)
    today = date.today().isoformat()
    batch_id = batch_id or iso_week_id()
    form_contact = load_form_contact()
    payload: dict[str, Any] = {
        "ok": True,
        "mode": "batch_week",
        "batch_id": batch_id,
        "batch_days": batch_days,
        "batch_start": today,
        "outreach_phase": phase,
        "daily_limit": daily_limit,
        "daily_limit_counts": "sent",
        "daily_candidates": daily_candidates,
        "weekly_quota": batch_days * daily_limit,
        "outreach_from": settings.get("outreach_from", outreach_from_default()),
        "outreach_note": settings.get(
            "outreach_note",
            "送信は松野個人・松野エステイト（matsuno.estate）。",
        ),
        "batch_progress": {
            "sent_ids": [],
            "skipped_ids": [],
            "failed_ids": [],
            "last_run_date": None,
            "days_completed": 0,
        },
        "contacted_vendors": contacted_vendors,
        "routes_contacted": routes_contacted,
        "group_contacted": group_contacted,
        "vendors": pending,
    }
    if form_contact:
        payload["form_contact"] = form_contact
    else:
        payload["form_contact_missing"] = True
        payload["form_contact_note"] = (
            "Mac .env.jarvis_private から form_contact を読めませんでした。"
            "送信前に松野へ確認。"
        )
    return payload


def grok_weekly_kickoff(payload: dict[str, Any]) -> str:
    phase = payload.get("outreach_phase")
    daily = payload.get("daily_limit")
    batch_id = payload.get("batch_id")
    n = len(payload.get("vendors") or [])
    contacted_n = len(payload.get("contacted_vendors") or [])
    first_id = (payload.get("vendors") or [{}])[0].get("id", "—")
    cand = payload.get("daily_candidates") or daily_candidate_limit(int(daily or 1))
    return f"""【週次バッチ開始 · Phase {phase} · {batch_id}】

添付 JSON が今週の作業キュー（最大 {n} 社 · 1日 {daily} 社上限は「送れた数」 · {payload.get('batch_days')} 日分）。
同じスレッド内で batch_progress を保持し、毎日「本日分」と言ったら、キューの続きから順に送り、送れた数が {daily} 社になったら止めてください（土日も同じ）。

ルール:
- 土日・祝日も平日と同じく「本日分」を送る。送らない曜日は無い（週末に止めない）
- 「本日分」と言われない日も、その日の分は土日を含めて毎日あるものとして続きから送る
- 送れた数で1日 {daily} 社まで（Phase {phase}）。超えない。skip・失敗は送れた数に数えない
- skip・失敗の分は、同じキューの次の社（補欠）で埋める。1日に試すのは最大 {cand} 社。キューに無い店は足さない
- 系列重複は skip（Instructions どおり）
{FORM_BLOCK_RULES}
- 送信ごとに --mark 行を報告
- その日終了時: 「本日完了（成功X / skipY / 失敗Z）」+ 日次 [Grok部長] 日報メール
- 土曜 or 日曜: 週次 [Grok部長] 週次 メール + 全 --mark 行一覧再掲
- キュー残り0または不足: 部長ボックスへの再依頼は不要。516／Jarvis の自律 refill（stall runner）を待つ。2日（土日も数える）空いたら Slack #ops を確認

既 contact 済み: {contacted_n} 社（JSON の contacted_vendors 参照）。
キュー先頭: {first_id} から。

以下 JSON です。"""


def extract_discovered_url(note: str) -> str:
    m = DISCOVERED_URL_RE.search(note or "")
    if not m:
        return ""
    return m.group(1).rstrip(".,)")


def _strip_quotes(value: str, *, loose: bool = False) -> str:
    """前後の対になった引用符を外す（入れ子も外す）。

    loose=True（id 用）は片側だけ残った引用符も外す。id に引用符は含まれないため。
    """
    s = (value or "").strip()
    while len(s) >= 2 and s[0] in _QUOTE_PAIRS and s[-1] == _QUOTE_PAIRS[s[0]]:
        s = s[1:-1].strip()
    if loose:
        s = s.strip(_QUOTE_CHARS).strip()
    return s


def is_placeholder_mark_id(vid: str) -> bool:
    """ひな形の文字が埋まらずに残った id か（{上のid} など）。"""
    v = (vid or "").strip()
    return not v or bool(_PLACEHOLDER_ID_RE.search(v)) or v.lower() in _PLACEHOLDER_ID_WORDS


_MARK_START_RE = re.compile(r"^\s*--mark\s+\S")
_MARK_STATUS_RE = re.compile(r"--status\s+\S")
_MARK_AT_RE = re.compile(r"--at\s+[\"'“「]?(\d{4}-\d{2}-\d{2})")
_OPEN_CLOSE = (('"', '"'), ("“", "”"), ("「", "」"), ("『", "』"))
_MAX_WRAP_JOIN = 4


def _mark_line_incomplete(line: str) -> bool:
    """--mark 行がメールの折り返しで途中切れか（--status の値・--note の値・閉じ引用符が無い）。"""
    tail = line[line.rfind("--mark"):]
    if not _MARK_STATUS_RE.search(tail):
        return True
    if re.search(r"--(?:note|at|status)\s*$", tail):
        return True
    m = re.search(r"--note\s+(.*)$", tail)
    if m:
        note = m.group(1)
        for op, cl in _OPEN_CLOSE:
            if note.startswith(op):
                body = note[len(op):]
                return cl not in body.replace('\\"', "")
    return False


def _join_wrapped_mark_lines(text: str) -> list[str]:
    """日報メールの固定幅折り返しでちぎれた --mark 行を 1 行に戻す（2026-12-06）。

    例: 「--mark mgmt-長いid --status」の次行が「contacted --note "…"」。
    次の行が空・別の --mark・📎 見出しなら継ぎ足さない。
    """
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if _MARK_START_RE.match(line):
            joins = 0
            while joins < _MAX_WRAP_JOIN and i < len(lines):
                nxt = lines[i].strip()
                if not nxt or "--mark" in nxt or nxt.startswith("📎"):
                    break
                if not (_mark_line_incomplete(line) or nxt.startswith(("--note", "--at"))):
                    break
                line = f"{line.rstrip()} {nxt}"
                i += 1
                joins += 1
        out.append(line)
    return out


def parse_mark_lines(text: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """--mark 行を (適用する行, 飛ばす行) に分けて返す（同一 id は最後 wins）。

    飛ばす行: ひな形のまま（{上のid} 等）の id と、継ぎ足しても --status の値が無い行。
    メールの折り返しでちぎれた行は継ぎ足してから読む。--at YYYY-MM-DD があれば送信日に使う。
    """
    by_id: dict[str, dict[str, str]] = {}
    skipped: dict[str, dict[str, str]] = {}
    for line in _join_wrapped_mark_lines(text):
        found = False
        for m in MARK_CMD_RE.finditer(line):
            found = True
            vid = _strip_quotes(m.group("id"), loose=True)
            raw_note = m.group("note_q") or m.group("note_sq") or ""
            note = _strip_quotes(raw_note)
            if m.group("note_q") and raw_note.startswith('"'):
                note = note.replace('\\"', '"')
            item = {
                "id": vid,
                "status": _strip_quotes(m.group("status"), loose=True).lower(),
                "note": note,
            }
            nxt = line.find("--mark", m.end())
            at_m = _MARK_AT_RE.search(line[m.end() : nxt if nxt >= 0 else len(line)])
            if at_m and _date_from_note(at_m.group(1)):
                item["at"] = at_m.group(1)
            if is_placeholder_mark_id(vid):
                item["raw_id"] = m.group("id")
                item["reason"] = "placeholder id"
                skipped[m.group("id")] = item
                continue
            by_id[vid] = item
        if not found and _MARK_START_RE.match(line) and "--status" in line:
            # 継ぎ足しても --status の値が無い（ちぎれたまま）。黙って捨てず飛ばした行として残す
            raw = line.split()[1] if len(line.split()) > 1 else ""
            skipped[raw] = {"id": _strip_quotes(raw, loose=True), "raw_id": raw, "status": "",
                            "note": "", "reason": "incomplete --mark line"}
    return list(by_id.values()), list(skipped.values())


def parse_mark_commands(text: str) -> list[dict[str, str]]:
    """Grok サマリー等から --mark 行を抽出（同一 id は最後 wins）。ひな形のままの行は除く。"""
    return parse_mark_lines(text)[0]


_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")


def _date_from_note(note: str) -> str:
    """note 内の最初の有効な YYYY-MM-DD（なければ空）。"""
    for m in _ISO_DATE_RE.finditer(note or ""):
        try:
            datetime.strptime(m.group(1), "%Y-%m-%d")
        except ValueError:
            continue
        return m.group(1)
    return ""


def _append_note_once(v: dict[str, Any], note: str) -> bool:
    """notes に未掲載のときだけ " | " で追記。変更したら True。"""
    if not note:
        return False
    cur = str(v.get("notes") or "")
    segs = [seg.strip() for seg in cur.split(" | ")]
    if note in segs:
        return False
    # note 自体が " | " を含む（"送信 2026-12-01 | discovered_url:…"）時は、連続した区切りとして載っているか
    parts = [seg.strip() for seg in note.split(" | ")]
    if len(parts) > 1 and any(segs[i : i + len(parts)] == parts for i in range(len(segs))):
        return False
    v["notes"] = note if not cur else f"{cur} | {note}"
    return True


def _route_mark_id(vid: str) -> str:
    """mark id の接頭辞から台帳を決める（mgmt- → 管理会社、repair- → 修繕、他は RE）。"""
    if vid.startswith("mgmt-"):
        return "mgmt"
    if vid.startswith("repair-"):
        return "repair"
    return "re"


# --- フォームの止まり（2026-12-18 4者協議の決まり5・2026-12-23 電話の道をやめた）---
# 営業お断り → skip（外す）。ロボット確認・Google のサインイン → 迂回せず、メールの宛先がある社だけ
# メールへ回す印。宛先が無い社は skip のまま（電話には回さない。次の社で埋める）。
FORM_BLOCK_SALES_RE = re.compile(
    r"営業(?:目的|活動|メール|電話)?(?:の|による)?(?:お?問い?合わせ|ご?連絡|ご?案内|ご?提案)?(?:は|に関しては)?"
    r"(?:お断り|ご遠慮|禁止|不可|受け付けて(?:い|お)りません)|セールス(?:は)?お断り"
)
FORM_BLOCK_ROBOT_RE = re.compile(
    r"re-?captcha|h-?captcha|captcha|turnstile|ロボット(?:確認|認証|チェック|ではありません|では)|画像認証",
    re.I,
)
FORM_BLOCK_SIGNIN_RE = re.compile(
    r"accounts\.google\.com|google\s*(?:アカウント|フォーム)?\s*(?:の|へ|に)?\s*(?:サインイン|ログイン)"
    r"|sign[\s-]?in\s+(?:to|with)\s+google|サインイン(?:が)?(?:必要|必須)",
    re.I,
)
FORM_BLOCK_LABEL = {
    "sales_refusal": "営業お断り",
    "robot": "ロボット確認",
    "google_signin": "Googleサインイン",
}
# 「営業お断りの記載なし」のような打ち消しは営業お断りに数えない
FORM_BLOCK_SALES_NEG_RE = re.compile(
    r"(?:営業(?:目的|活動|メール|電話)?(?:の|による)?(?:お?問い?合わせ|ご?連絡|ご?案内|ご?提案)?(?:は|に関しては)?"
    r"(?:お断り|ご遠慮|禁止|不可)|セールス(?:は)?お断り)"
    r"(?:の)?(?:記載|表記|文言|表示)?(?:は|が)?(?:なし|無し|ない|無い|見当たらない|見当たらず)"
)
FORM_REROUTE_TAG = "経路:メールへ"
# 12/23 より前に付けた印（読み側で同じ扱いにする。台帳は書き換えない）
FORM_REROUTE_TAGS = (FORM_REROUTE_TAG, "経路:メール・電話へ")
FORM_BLOCK_RULES = (
    "- フォームの止まり: 「営業お断り」は送らず `--status skip --note \"営業お断り\"`。"
    "ロボット確認・Googleのサインインは迂回しない（解かない・ログインしない）。電話はしない。"
    "`--status skip --note \"ロボット確認\"`（または \"Googleサインイン\"）と書けば、"
    "メールの宛先がある社は台帳でメールへ回す印、無い社は skip のまま"
    "（どちらもその社は送れた数に数えず、キューの次の社で埋める）。"
    "確認ダイアログが通らない・完了画面が出ない時は `--status pending --note \"未実行 YYYY-MM-DD 確認ダイアログ\"`"
    "（日付は試した日）。2日続けて未実行の社は台帳が自動で skip（見送り）にするので、次の社で埋める"
)

# --- 未実行（2026-12-25）: 送信を試したが確認ダイアログが通らない・完了画面が出ない ---
# 1日目は候補に残し、2日目（別の日の試み）で skip。メール・電話には回さない（送れていた時の二重連絡を避ける）。
UNEXECUTED_RE = re.compile(
    r"未実行(?!な[しい])"
    r"|確認ダイアログ[^|]{0,12}?(?:通ら|通せ|進ま|進め|キャンセル|閉じ|応答な|反応し?な|反応せ)"
    r"|完了画面[^|]{0,6}?(?:なし|無し|未表示|出な|出ず|出ませ|進ま|表示されな|表示されず|確認でき(?:な|ず))"
)
UNEXECUTED_TAG = "未実行日:"
UNEXECUTED_SKIP_DAYS = 2
UNEXECUTED_SKIP_NOTE = "見送り: 2日続けて未実行"


def unexecuted_days(v: dict[str, Any]) -> set[str]:
    """台帳の notes に残した未実行の日（同じ日は1回）。"""
    return set(re.findall(re.escape(UNEXECUTED_TAG) + r"(\d{4}-\d{2}-\d{2})", str(v.get("notes") or "")))


def classify_form_block(note: str) -> str:
    """mark の note からフォームの止まりを分類。sales_refusal | robot | google_signin | ""。"""
    t = str(note or "")
    if not t:
        return ""
    if FORM_BLOCK_SALES_RE.search(FORM_BLOCK_SALES_NEG_RE.sub("", t)):
        return "sales_refusal"
    if FORM_BLOCK_ROBOT_RE.search(t):
        return "robot"
    if FORM_BLOCK_SIGNIN_RE.search(t):
        return "google_signin"
    return ""


def _reroute_from_form(v: dict[str, Any], block: str) -> bool:
    """ロボット確認・Googleサインインで止まった社を、フォームからメールへ回す印を付ける。

    メールの宛先がある社だけ呼ぶ（無い社は skip のまま・電話には回さない）。
    """
    changed = False
    if str(v.get("channel") or "") != "email":
        v["channel"] = "email"
        changed = True
    if _append_note_once(v, f"{FORM_REROUTE_TAG}（フォーム止まり: {FORM_BLOCK_LABEL[block]}）"):
        changed = True
    return changed


def _apply_one_mark(
    v: dict[str, Any], *, status: str, note: str, send_date: str, kind: str
) -> bool:
    """1 社へ mark を冪等に反映。変更があれば True。

    すでに contacted/replied の社へ contacted を再掲しても status・日付は触らない。
    フォームの止まり（note で判定・contacted/replied 以外）: 営業お断りは skip（送り済みの社でも。送った記録は残す）、
    ロボット確認・Googleサインインは、メールの宛先がある社だけ skip にせず候補に残して経路をメールへ回す。
    宛先が無い社は skip（電話には回さない・2026-12-23）。
    未実行（status=pending/discovered で note が「未実行」等）: 1日目は候補のまま日付を残し、2日目で skip（2026-12-25）。
    """
    changed = False
    already_contacted = str(v.get("status") or "") in ("contacted", "replied") or bool(
        str(v.get("contacted_at") or "").strip() or str(v.get("precheck_sent_at") or "").strip()
    )
    block = classify_form_block(note) if status not in ("contacted", "replied") else ""
    if block in ("robot", "google_signin") and already_contacted:
        # 送り済みの社にロボット確認・サインインの印が来ても、status・送った記録・経路は変えない
        # （pending に戻すと二重送信の道になる・PR #1305 点検）。営業お断りの skip は通す
        return False
    if block == "sales_refusal":
        status = "skip"
    elif block in ("robot", "google_signin"):
        if vendor_email(v):
            cur = str(v.get("status") or "pending")
            status = cur if cur in ("pending", "discovered") else "pending"
            if _reroute_from_form(v, block):
                changed = True
        else:
            status = "skip"
    elif status in ("pending", "discovered") and UNEXECUTED_RE.search(note or ""):
        cur = str(v.get("status") or "pending")
        if already_contacted or cur not in ("pending", "discovered"):
            # 送り済み・見送り済みの社を候補に戻さない（古い印の再取込でも送信の道を増やさない）
            return False
        status = cur
        if _append_note_once(v, f"{UNEXECUTED_TAG}{send_date}"):
            changed = True
        if len(unexecuted_days(v)) >= UNEXECUTED_SKIP_DAYS:
            status = "skip"
            _append_note_once(v, UNEXECUTED_SKIP_NOTE)
    if status == "contacted" and already_contacted:
        pass  # 再掲: status / contacted_at / precheck_sent_at は据え置き
    else:
        if v.get("status") != status:
            v["status"] = status
            changed = True
        if status == "contacted":
            v["contacted_at"] = send_date
            if kind == "mgmt":
                v["precheck_sent_at"] = send_date
            changed = True
        if status == "replied":
            if not str(v.get("replied_at") or "").strip():
                v["replied_at"] = send_date
                changed = True
            if kind == "mgmt" and not str(v.get("contacted_at") or "").strip():
                v["contacted_at"] = send_date
                changed = True
    if _append_note_once(v, note):
        changed = True
    if changed:
        v["updated_at"] = now_iso()
    return changed


def apply_marks_from_text(
    text: str, *, dry_run: bool, default_date: str | None = None, source: str = "orca"
) -> dict[str, Any]:
    """日報等の --mark 行を台帳へ反映（冪等）。

    mgmt- は管理会社台帳、repair- は修繕台帳、他は RE 台帳。
    送信日は note の YYYY-MM-DD → default_date（メール日付 JST）→ 今日 JST。
    段階2（DB 正本）では re / mgmt は記録表 kurashift_vendor_marks へ INSERT して反映する
    （source=orca。日報メールは hawk）。修繕台帳（repair-）は従来どおり YAML。
    """
    cmds, placeholders = parse_mark_lines(text)
    skipped = [{"id": p["raw_id"], "status": p["status"], "reason": p.get("reason") or "placeholder id"}
               for p in placeholders]
    if not cmds:
        if skipped:
            # ひな形だけの行は適用しない。失敗の再試行も続けず、飛ばした事実を結果に残す
            return {"ok": True, "parsed": 0, "applied": 0, "applied_items": [], "unchanged": 0,
                    "failed": 0, "url_updates": [], "errors": [], "dry_run": dry_run,
                    "skipped": len(skipped), "skipped_items": skipped}
        return {"ok": False, "error": "no --mark commands found", "parsed": 0}
    if not ledger_db_mode():
        out = _apply_marks_yaml(cmds, dry_run=dry_run, default_date=default_date)
    else:
        out = _apply_marks_db(cmds, dry_run=dry_run, default_date=default_date, source=source)
    out["skipped"] = len(skipped)
    out["skipped_items"] = skipped
    return out


def _apply_marks_db(
    cmds: list[dict[str, str]], *, dry_run: bool, default_date: str | None, source: str
) -> dict[str, Any]:
    from jarvis_kurashift_vendor_marks_apply import record_and_apply

    db_cmds = [c for c in cmds if _route_mark_id(c["id"]) in ("re", "mgmt")]
    other = [c for c in cmds if _route_mark_id(c["id"]) not in ("re", "mgmt")]
    marks = []
    for c in db_cmds:
        extra: dict[str, Any] = {}
        if c.get("at"):
            extra["at"] = c["at"]
        elif default_date and not _date_from_note(c["note"]):
            extra["at"] = default_date
        marks.append(
            {"list": _route_mark_id(c["id"]), "vendor_id": c["id"], "status": c["status"],
             "note": c["note"], "extra": extra}
        )
    res = record_and_apply(marks, source=source, dry_run=dry_run) if marks else {
        "applied_items": [], "errors": [], "unchanged": 0}
    by_id = {c["id"]: c for c in db_cmds}
    applied = [
        {"id": it["vendor_id"], "status": it["status"], "note": by_id.get(it["vendor_id"], {}).get("note", ""),
         "ledger": it["list"]}
        for it in res.get("applied_items") or []
    ]
    errors = [{"id": e.get("vendor_id"), "error": e.get("error")} for e in res.get("errors") or []]
    unchanged = int(res.get("unchanged") or 0)
    url_updates: list[dict[str, str]] = []
    if other:
        o = _apply_marks_yaml(other, dry_run=dry_run, default_date=default_date)
        applied += o.get("applied_items") or []
        errors += o.get("errors") or []
        unchanged += int(o.get("unchanged") or 0)
        url_updates += o.get("url_updates") or []
    return {
        "ok": len(errors) == 0,
        "parsed": len(cmds),
        "applied": len(applied),
        "applied_items": applied,
        "unchanged": unchanged,
        "failed": len(errors),
        "url_updates": url_updates,
        "errors": errors,
        "dry_run": dry_run,
        "backend": "supabase",
    }


def _apply_marks_yaml(
    cmds: list[dict[str, str]], *, dry_run: bool, default_date: str | None = None
) -> dict[str, Any]:
    import importlib

    kinds: dict[str, Any] = {}

    def _ledger(kind: str) -> dict[str, Any]:
        if kind not in kinds:
            if kind == "re":
                mod: Any = sys.modules[__name__]
            elif kind == "mgmt":
                mod = importlib.import_module("jarvis_kurashift_mgmt_vendor_list")
            else:
                mod = importlib.import_module("jarvis_kurashift_repair_vendor_list")
            data = mod.load_list()
            kinds[kind] = {"mod": mod, "data": data, "index": mod.vendor_index(data), "dirty": False}
        return kinds[kind]

    applied: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    url_updates: list[dict[str, str]] = []
    fallback_date = default_date or today_jst()
    for cmd in cmds:
        vid = cmd["id"]
        status = cmd["status"]
        note = cmd["note"]
        if status not in STATUSES:
            errors.append({"id": vid, "error": f"invalid status: {status}"})
            continue
        kind = _route_mark_id(vid)
        try:
            led = _ledger(kind)
        except Exception as e:  # noqa: BLE001
            errors.append({"id": vid, "error": f"ledger load failed ({kind}): {type(e).__name__}"})
            continue
        v = led["index"].get(vid)
        if not v:
            errors.append({"id": vid, "error": f"vendor not found ({kind})"})
            continue
        send_date = cmd.get("at") or _date_from_note(note) or fallback_date
        changed = _apply_one_mark(v, status=status, note=note, send_date=send_date, kind=kind)
        discovered = extract_discovered_url(note)
        if discovered:
            if not str(v.get("contact_url") or "").strip():
                v["contact_url"] = discovered
                url_updates.append({"id": vid, "contact_url": discovered})
                changed = True
            if not str(v.get("url") or "").strip():
                v["url"] = discovered
                changed = True
        item = {"id": vid, "status": status, "note": note, "ledger": kind}
        if changed:
            led["dirty"] = True
            applied.append(item)
        else:
            unchanged.append(item)
    if not dry_run:
        for led in kinds.values():
            if led["dirty"]:
                led["mod"].save_list(led["data"])
    return {
        "ok": len(errors) == 0,
        "parsed": len(cmds),
        "applied": len(applied),
        "applied_items": applied,
        "unchanged": len(unchanged),
        "failed": len(errors),
        "url_updates": url_updates,
        "errors": errors,
        "dry_run": dry_run,
    }


def mark_vendor(
    vid: str,
    *,
    status: str,
    note: str = "",
    result: str = "",
    dry_run: bool,
) -> dict[str, Any]:
    if status not in STATUSES:
        return {"ok": False, "error": f"invalid status: {status}"}
    if ledger_db_mode():
        return mark_via_record(
            "re", vid, status=status, note=note, extra={"result": result}, dry_run=dry_run
        )
    data = load_list()
    by_id = vendor_index(data)
    v = by_id.get(vid)
    if not v:
        return {"ok": False, "error": f"vendor not found: {vid}"}
    today = today_jst()
    v["status"] = status
    if note:
        v["notes"] = note if not v.get("notes") else f"{v['notes']} | {note}"
    if result:
        v["last_result"] = result
    if status == "contacted":
        v["contacted_at"] = today
        if not note:
            note = "個人送信(estate)"
    if status == "replied":
        v["replied_at"] = today
    v["updated_at"] = now_iso()
    ensure_alive_fields(v, kind="re")
    if not dry_run:
        save_list(data)
    return {"ok": True, "vendor": v, "dry_run": dry_run}


def mark_via_record(
    kind: str,
    vid: str,
    *,
    status: str,
    note: str,
    extra: dict[str, Any],
    dry_run: bool,
    source: str = "orca",
) -> dict[str, Any]:
    """段階2: --mark を記録表へ INSERT してすぐ反映（Slack への貼り付けは不要）。

    規則は --apply-marks と同じ（送信済みの社への contacted 再掲は日付を変えない）。
    """
    from jarvis_kurashift_vendor_marks_apply import record_and_apply

    res = record_and_apply(
        [{"list": kind, "vendor_id": vid, "status": status, "note": note, "extra": extra}],
        source=source,
        dry_run=dry_run,
    )
    errs = res.get("errors") or []
    out: dict[str, Any] = {
        "ok": not errs,
        "backend": "supabase",
        "result": "error" if errs else ("applied" if res.get("applied") else "unchanged"),
        "dry_run": dry_run,
    }
    if errs:
        out["error"] = errs[0].get("error")
    return out


def append_vendor_note(
    vid: str,
    note: str,
    *,
    dry_run: bool,
) -> dict[str, Any]:
    """status / replied_at を変えず notes のみ追記（返信判断用）。"""
    note = (note or "").strip()
    if not note:
        return {"ok": False, "error": "note required"}
    data = load_list()
    by_id = vendor_index(data)
    v = by_id.get(vid)
    if not v:
        return {"ok": False, "error": f"vendor not found: {vid}"}
    prev = str(v.get("notes") or "").strip()
    v["notes"] = note if not prev else f"{prev} | {note}"
    v["updated_at"] = now_iso()
    ensure_alive_fields(v, kind="re")
    if not dry_run:
        save_list(data)
    return {"ok": True, "vendor": v, "dry_run": dry_run}


def mark_vendor_alive(
    vid: str,
    *,
    alive_status: str,
    method: str = "phone",
    note: str = "",
    dry_run: bool,
) -> dict[str, Any]:
    st = (alive_status or "").strip().lower()
    if st not in ALIVE_STATUSES or st == "stale":
        if st != "ok" and st != "fail" and st != "unknown":
            return {"ok": False, "error": f"invalid alive_status: {alive_status}"}
    data = load_list()
    by_id = vendor_index(data)
    v = by_id.get(vid)
    if not v:
        return {"ok": False, "error": f"vendor not found: {vid}"}
    try:
        mark_alive_fields(
            v,
            status=st,
            method=method,
            note=note,
            kind="re",
        )
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if not dry_run:
        save_list(data)
    return {
        "ok": True,
        "vendor": v,
        "alive_effective": effective_alive_status(v, kind="re"),
        "dry_run": dry_run,
    }


def alive_queue(*, limit: int = 2) -> list[dict[str, Any]]:
    data = load_list()
    vendors = [v for v in (data.get("vendors") or []) if isinstance(v, dict)]
    for v in vendors:
        ensure_alive_fields(v, kind="re")
    return build_alive_queue(vendors, kind="re", limit=limit)


def grok_discovery_prompt() -> str:
    data = load_list()
    settings = data.get("settings") or {}
    limit = discovery_daily_limit(settings)
    phase, _ = outreach_phase_settings(settings)
    areas = settings.get("target_areas") or ["愛知県", "岐阜県", "三重県"]
    existing = [
        f"- {v.get('name')} ({v.get('area') or '—'})"
        for v in (data.get("vendors") or [])[:40]
    ]
    areas_s = "、".join(areas)
    block = "\n".join(existing) if existing else "（まだなし）"
    return f"""【Grok 業者探索 — 日次 {limit} 件 · Phase {phase}】

対象: {areas_s} の **戸建・投資向け地場不動産**（大手全国チェーンは優先度低）
1日 **{limit} 社まで** 新規発見し、下記 YAML 追記ブロックで出力すること。
既存リストと **重複会社は載せない**。

## 既存（抜粋・重複禁止）
{block}

## 各社の調査
- 公式サイト・問合せURL
- 戸建/投資実績の有無（なければ skip 候補）
- 問合せは **まだ送らない**（discovered のみ。送信は別タスク）

## 出力形式（このブロックだけ返す）
```yaml
vendors:
  - name: "会社名"
    area: "愛知県〇〇市"
    prefecture: "愛知県"
    city: "〇〇市"
    url: "https://..."
    contact_url: "https://.../contact"
    channel: web_form
    contact_email: ""
    status: discovered
    source: grok_discovery
    notes: "戸建あり。理由1行"
```

完了後: 「追加 N 件」と1行サマリー。
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--import-csv", metavar="PATH")
    ap.add_argument(
        "--import-xlsx",
        metavar="PATH",
        help="神大家地場リスト Excel（地場不動産業者一覧_*.xlsx）",
    )
    ap.add_argument("--merge-append", metavar="PATH", help="Grok 追記 YAML をマージ")
    ap.add_argument(
        "--peer-add",
        action="store_true",
        help="仲間紹介を priority=0 でキュー先頭に差し込む",
    )
    ap.add_argument("--name", default="", help="--peer-add 用 社名")
    ap.add_argument("--area", default="", help="--peer-add 用 エリア（例: 愛知県名古屋市）")
    ap.add_argument("--prefecture", default="", help="--peer-add 用 都道府県")
    ap.add_argument("--city", default="", help="--peer-add 用 市区町村")
    ap.add_argument("--url", default="", help="--peer-add 用 公式URL")
    ap.add_argument("--contact-url", default="", help="--peer-add 用 問合せURL")
    ap.add_argument("--email", default="", help="--peer-add 用 問合せメール")
    ap.add_argument("--phone", default="", help="--peer-add 用 電話")
    ap.add_argument(
        "--reason",
        default="",
        help="--peer-add 用 priority_reason（例: peer_referral:戸建良いと聞いた）",
    )
    ap.add_argument(
        "--until",
        default="",
        help="--peer-add 用 priority_until YYYY-MM-DD（省略時=今日+7日）",
    )
    ap.add_argument("--notes", default="", help="--peer-add 用 notes")
    ap.add_argument("--next", type=int, default=0, help="次に問合せする pending 件数表示")
    ap.add_argument(
        "--batch-week",
        action="store_true",
        help="Grok 週次バッチ用 JSON（batch_days × daily_limit 件）",
    )
    ap.add_argument(
        "--batch-days",
        type=int,
        default=7,
        help="--batch-week の日数（既定7）",
    )
    ap.add_argument(
        "--outreach-phase",
        type=int,
        default=0,
        help="Phase 上書き（1|2|3）。0=YAML settings 従う",
    )
    ap.add_argument(
        "--grok-kickoff",
        action="store_true",
        help="--batch-week 時に Grok キックオフ文を JSON の前に出力",
    )
    ap.add_argument(
        "--kickoff-only",
        action="store_true",
        help="--batch-week と併用。キックオフ文のみ（JSON なし）",
    )
    ap.add_argument("--mark", metavar="ID")
    ap.add_argument(
        "--append-note",
        metavar="ID",
        help="status を変えず notes のみ追記（返信判断用）",
    )
    ap.add_argument("--status", default="contacted")
    ap.add_argument("--note", default="")
    ap.add_argument("--result", default="")
    ap.add_argument(
        "--mark-alive",
        metavar="ID",
        help="生存確認結果を記録（電話キュー等）",
    )
    ap.add_argument(
        "--alive-status",
        default="ok",
        help="ok|fail|unknown（--mark-alive 用）",
    )
    ap.add_argument(
        "--alive-method",
        default="phone",
        help="web|phone|both（--mark-alive 用）",
    )
    ap.add_argument(
        "--alive-queue",
        action="store_true",
        help="電話確認キュー（期限切れ優先）",
    )
    ap.add_argument("--limit", type=int, default=2, help="--alive-queue 件数")
    ap.add_argument("--grok-discovery-prompt", action="store_true")
    ap.add_argument(
        "--apply-marks",
        metavar="PATH",
        help="Grok サマリー等の --mark 行を一括反映（- で stdin）",
    )
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--merge",
        action="store_true",
        help="--import-xlsx 時に既存リストを残して追加・更新",
    )
    args = ap.parse_args()

    if args.alive_queue:
        items = alive_queue(limit=max(1, args.limit))
        body = {
            "ok": True,
            "kind": "re",
            "due_days_default": 180,
            "count": len(items),
            "vendors": [
                {
                    **{k: v.get(k) for k in (
                        "id", "name", "area", "phone", "url", "contact_url",
                        "alive_checked_at", "alive_status", "alive_method",
                        "alive_note", "alive_due_days",
                    )},
                    "alive_effective": effective_alive_status(v, kind="re"),
                    "alive_ok": is_alive_ok(v, kind="re"),
                }
                for v in items
            ],
        }
        print(json.dumps(body, ensure_ascii=False, indent=2))
        return 0

    if args.mark_alive:
        out = mark_vendor_alive(
            args.mark_alive,
            alive_status=args.alive_status,
            method=args.alive_method,
            note=args.note,
            dry_run=args.dry_run,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1

    if args.grok_discovery_prompt:
        print(grok_discovery_prompt())
        return 0

    if args.import_xlsx:
        out = import_kamiooya_xlsx(
            Path(args.import_xlsx), dry_run=args.dry_run, merge=args.merge
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"VENDOR_LIST_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return 0

    if args.import_csv:
        out = import_csv(Path(args.import_csv), dry_run=args.dry_run)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"VENDOR_LIST_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return 0

    if args.merge_append:
        raw = yaml.safe_load(Path(args.merge_append).read_text(encoding="utf-8")) or {}
        vendors = raw.get("vendors") if isinstance(raw, dict) else raw
        if not isinstance(vendors, list):
            print(json.dumps({"ok": False, "error": "no vendors list in file"}, ensure_ascii=False))
            return 1
        out = merge_vendors(vendors, dry_run=args.dry_run)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"VENDOR_LIST_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return 0

    if args.peer_add:
        out = peer_add_vendor(
            name=args.name,
            area=args.area,
            prefecture=args.prefecture,
            city=args.city,
            url=args.url,
            contact_url=args.contact_url,
            contact_email=args.email,
            phone=args.phone,
            reason=args.reason,
            until=args.until,
            notes=args.notes,
            dry_run=args.dry_run,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"VENDOR_LIST_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return 0 if out.get("ok") else 1

    if args.append_note:
        out = append_vendor_note(args.append_note, args.note, dry_run=args.dry_run)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"VENDOR_LIST_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return 0 if out.get("ok") else 1

    if args.mark:
        out = mark_vendor(
            args.mark,
            status=args.status,
            note=args.note,
            result=args.result,
            dry_run=args.dry_run,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1

    if args.apply_marks:
        p = args.apply_marks
        if p == "-":
            text = sys.stdin.read()
        else:
            text = Path(p).read_text(encoding="utf-8")
        out = apply_marks_from_text(text, dry_run=args.dry_run)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"VENDOR_LIST_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return 0 if out.get("ok") else 1

    if args.next > 0:
        items = next_pending(limit=args.next)
        data = load_list()
        settings = data.get("settings") or {}
        phase, daily_limit = outreach_phase_settings(settings)
        contacted_vendors, routes_contacted, group_contacted = contacted_snapshot(data)
        body: dict[str, Any] = {
            "ok": True,
            "count": len(items),
            "outreach_phase": phase,
            "daily_limit": daily_limit,
            "outreach_from": settings.get(
                "outreach_from", outreach_from_default()
            ),
            "outreach_note": settings.get("outreach_note", ""),
            "contacted_vendors": contacted_vendors,
            "routes_contacted": routes_contacted,
            "group_contacted": group_contacted,
            "vendors": [enrich_vendor(v) for v in items],
        }
        fc = load_form_contact()
        if fc:
            body["form_contact"] = fc
        print(json.dumps(body, ensure_ascii=False, indent=2))
        return 0

    if args.batch_week:
        phase_override = args.outreach_phase if args.outreach_phase > 0 else None
        payload = build_batch_week_payload(
            batch_days=max(1, args.batch_days),
            outreach_phase=phase_override,
        )
        if args.grok_kickoff or args.kickoff_only:
            print(grok_weekly_kickoff(payload))
            print()
        if not args.kickoff_only:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.summary or len(sys.argv) == 1:
        out = summary()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    # 台帳が変わったら GHA 見守り用 Secret へ追従（dry-run・GHA 内では何もしない）
    from jarvis_vendor_list_secret_sync import run_with_secret_sync

    raise SystemExit(run_with_secret_sync(main, LIST_PATH, "KURASHIFT_RE_VENDOR_LIST_B64"))

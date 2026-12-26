#!/usr/bin/env python3
"""S9 管理会社開拓リスト — Excel 取込・状態・生存確認。

目的:
  空室対策で声をかける管理会社の台帳を、Excel の一覧から取り込み、次に連絡する先を選び、
  連絡・生存確認の結果を印として残す。送信そのものはしない（JSON を出すだけ）。

正本: Supabase kurashift_re_mgmt_vendors（JARVIS_VENDOR_LEDGER_BACKEND=supabase）。
YAML 台帳は廃止（2026-12-09）。Excel 正本（空室一括送信）は壊さない。

入力:
  --import-xlsx の Excel（既定の置き場は下の設定の順で決める）／--merge-append の YAML
  台帳（Supabase。env が無い時は config/kurashift_mgmt_vendor_list.yaml か見本 YAML）
出力:
  標準出力に JSON（--import-xlsx は最後に MGMT_VENDOR_LIST_RESULT:{...} の1行も出す）。
  --mark / --mark-alive / --import-xlsx / --merge-append / --backfill-lanes は台帳へ書く
  （--dry-run なら書かない）。書いた時だけ __main__ が GHA 見守り用 Secret へ追従する
  （jarvis_vendor_list_secret_sync。--dry-run・GHA 内・JARVIS_VENDOR_LIST_SECRET_SYNC_DISABLE=1 では何もしない）。
終了コード: 0 成功／1 --mark・--mark-alive・--merge-append の失敗

必要な設定（名前は config/personal.example.env。実値は .env.jarvis_private を source して渡す）:
  JARVIS_VENDOR_LEDGER_BACKEND=supabase と JARVIS_SUPABASE_URL／JARVIS_SUPABASE_SERVICE_ROLE_KEY
    … 台帳の読み書き（値は環境変数から読むだけ。表示・ログに出さない）
  KURASHIFT_MGMT_VENDOR_XLSX … 取込む Excel（任意。無ければ JARVIS_ONEDRIVE_ROOT、
    それも無ければ $HOME/Library/CloudStorage/OneDrive-個人用 の下の従来の場所）
  OWNER_NAME … 件名「…所有している〇〇です」の呼び名（環境変数 → .env.jarvis_private の順。
    無ければ「オーナー」にして stderr に1行）
  MGMT_SHARE_URL_COMMON／MGMT_SHARE_URL_KITA／MGMT_SHARE_URL_MIDORI … 案内の共有フォルダ
    （任意。無ければ config/kurashift_mgmt_share_folders.yaml の template_defaults）
  KURASHIFT_MGMT_LANE_TEXT_JSON … レーンごとの地域の言い方（任意。例
    {"kita_shiga": {"area_phrase": "〇〇市△区（□□駅周辺）", "subject_area": "〇〇市△区"}}。
    無ければ従来の既定）
  携帯番号は非公開設定 config/owner_contact.private.json（jarvis_private_config）から読む。

画面: ブラウザは開かない（画面なし・SSH・launchd でそのまま動く。headless の切替は不要）。

実行例（リポの checkout で。Python は PyYAML・supabase・openpyxl の入った物。既出の JARVIS_PYTHON_MAC）:
  set -a; source .env.jarvis_private; set +a
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_kurashift_mgmt_vendor_list.py --summary
  "$PY" scripts/jarvis_kurashift_mgmt_vendor_list.py --import-xlsx --merge --dry-run
  "$PY" scripts/jarvis_kurashift_mgmt_vendor_list.py --import-xlsx "path/to/一覧.xlsx" --merge
  "$PY" scripts/jarvis_kurashift_mgmt_vendor_list.py --next 2
  "$PY" scripts/jarvis_kurashift_mgmt_vendor_list.py \\
    --mark ID --status contacted --note "Web送信"
  "$PY" scripts/jarvis_kurashift_mgmt_vendor_list.py \\
    --mark-alive ID --alive-status ok --alive-method phone
  "$PY" scripts/jarvis_kurashift_mgmt_vendor_list.py --alive-queue --limit 2
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_private_config as private_config  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

from jarvis_vendor_url_lib import (  # noqa: E402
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

LIST_PATH = REPO / "config" / "kurashift_mgmt_vendor_list.yaml"
EXAMPLE_PATH = REPO / "config" / "kurashift_mgmt_vendor_list.example.yaml"
SHARE_CFG_PATH = REPO / "config" / "kurashift_mgmt_share_folders.yaml"

XLSX_ENV = "KURASHIFT_MGMT_VENDOR_XLSX"
ONEDRIVE_ROOT_ENV = "JARVIS_ONEDRIVE_ROOT"
ONEDRIVE_ROOT_DEFAULT = Path("Library/CloudStorage/OneDrive-個人用")
XLSX_REL_DEFAULT = Path(
    "215_神・大家さん倶楽部/20_【空室対策】【修繕】【売却】/"
    "21_【空室対策】募集,ステージング,物件管理/★管理会社一覧.xlsx"
)
LANE_TEXT_ENV = "KURASHIFT_MGMT_LANE_TEXT_JSON"
OWNER_NAME_FALLBACK = "オーナー"


def default_xlsx(
    env: Mapping[str, str] | None = None, home: Path | None = None
) -> Path:
    """取込む Excel: KURASHIFT_MGMT_VENDOR_XLSX → JARVIS_ONEDRIVE_ROOT/従来の相対 → $HOME の OneDrive。"""
    env = os.environ if env is None else env
    val = (env.get(XLSX_ENV) or "").strip()
    if val:
        return Path(val).expanduser()
    root = (env.get(ONEDRIVE_ROOT_ENV) or "").strip()
    base = Path(root).expanduser() if root else (home or Path.home()) / ONEDRIVE_ROOT_DEFAULT
    return base / XLSX_REL_DEFAULT


STATUSES = frozenset(
    {"pending", "contacted", "replied", "skip", "discovered", "invalid"}
)
LANES = frozenset({"kita_shiga", "midori_caramel", "both"})
AREA_PHRASE = {
    "kita_shiga": "名古屋市北区（志賀本通駅周辺）",
    "midori_caramel": "名古屋市緑区（キャラメル）",
    "both": "名古屋市北区（志賀本通）および緑区",
}
# 件名「【空室対策のご相談】<subject_area>にアパートを所有している<呼び名>です」の地域
SUBJECT_AREA = {
    "kita_shiga": "名古屋市北区",
    "midori_caramel": "名古屋市緑区",
    "both": "名古屋市北区",
}


def lane_texts(env: Mapping[str, str] | None = None) -> dict[str, dict[str, str]]:
    """レーンごとの area_phrase／subject_area。KURASHIFT_MGMT_LANE_TEXT_JSON で上書き（無ければ既定）。

    JSON が壊れている・型が違う時は既定のまま（中身はログに出さない）。
    """
    env = os.environ if env is None else env
    out = {
        lane: {"area_phrase": AREA_PHRASE[lane], "subject_area": SUBJECT_AREA[lane]}
        for lane in AREA_PHRASE
    }
    raw = (env.get(LANE_TEXT_ENV) or "").strip()
    if not raw:
        return out
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        print(f"# {LANE_TEXT_ENV} を JSON として読めないので既定を使う", file=sys.stderr)
        return out
    if not isinstance(data, dict):
        return out
    for lane, row in data.items():
        if lane not in out or not isinstance(row, dict):
            continue
        for key in ("area_phrase", "subject_area"):
            val = row.get(key)
            if isinstance(val, str) and val.strip():
                out[lane][key] = val.strip()
    return out


def owner_name() -> str:
    """件名の呼び名。OWNER_NAME（環境変数 → .env.jarvis_private）。無ければ「オーナー」。"""
    name = personal_value("OWNER_NAME").strip()
    if not name:
        print("# OWNER_NAME が未設定のため件名の呼び名を「オーナー」にした", file=sys.stderr)
        return OWNER_NAME_FALLBACK
    return name


def precheck_subject(lane: str, owner: str, texts: dict[str, dict[str, str]]) -> str:
    area = (texts.get(lane) or texts["kita_shiga"])["subject_area"]
    return f"【空室対策のご相談】{area}にアパートを所有している{owner}です"


# 同じ宛先に二重送信しないための判定（S2 の系列重複ルールを S9 にも適用）
FREE_MAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.co.jp",
        "yahoo.ne.jp",
        "outlook.com",
        "outlook.jp",
        "hotmail.com",
        "icloud.com",
        "me.com",
        "docomo.ne.jp",
        "au.com",
        "ezweb.ne.jp",
        "softbank.ne.jp",
        "ocn.ne.jp",
        "nifty.com",
        "biglobe.ne.jp",
        "so-net.ne.jp",
        "plala.or.jp",
        "infoseek.jp",
        "excite.co.jp",
    }
)
CONTACTED_STATUSES = frozenset({"contacted", "replied"})


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def today_jst() -> str:
    """業務日（contacted_at 等）。UTC 日付だと JST 0時台に前日ずれする。"""
    return datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()


def load_share_urls() -> dict[str, str]:
    """MGMT_SHARE_URL_* または kurashift_mgmt_share_folders.yaml。"""
    out = {
        "common": (os.environ.get("MGMT_SHARE_URL_COMMON") or "").strip(),
        "kita_shiga": (os.environ.get("MGMT_SHARE_URL_KITA") or "").strip(),
        "midori_caramel": (os.environ.get("MGMT_SHARE_URL_MIDORI") or "").strip(),
    }
    if SHARE_CFG_PATH.is_file():
        try:
            cfg = yaml.safe_load(SHARE_CFG_PATH.read_text(encoding="utf-8")) or {}
            defaults = cfg.get("template_defaults") or {}
            for k in ("common", "kita_shiga", "midori_caramel"):
                if not out[k] and defaults.get(k):
                    out[k] = str(defaults[k]).strip()
        except Exception:
            pass
    return out


def infer_property_lane(
    *,
    property_area: str = "",
    city: str = "",
    notes: str = "",
    explicit: str = "",
) -> str:
    ex = (explicit or "").strip()
    if ex in LANES:
        return ex
    # Excel レーン列の日本語
    if ex in ("北区", "志賀", "kita"):
        return "kita_shiga"
    if ex in ("緑区", "キャラメル", "midori"):
        return "midori_caramel"
    blob = f"{property_area} {city} {notes}"
    has_midori = "緑区" in blob or "キャラメル" in blob
    has_kita = "北区" in blob or "志賀" in blob
    if has_midori and has_kita:
        return "both"
    if has_midori:
        return "midori_caramel"
    return "kita_shiga"


def ensure_precheck_fields(v: dict[str, Any]) -> None:
    if "vacancy_listing_ok" not in v:
        v["vacancy_listing_ok"] = None
    if not v.get("property_lane"):
        v["property_lane"] = infer_property_lane(
            property_area=str(v.get("property_area") or ""),
            city=str(v.get("city") or ""),
            notes=str(v.get("notes") or ""),
        )
    v.setdefault("precheck_sent_at", "")


def slug_id(name: str, area: str = "") -> str:
    base = f"mgmt-{name}-{area}".strip().lower()
    base = re.sub(r"\s+", "-", base)
    base = re.sub(r"[^a-z0-9\-ぁ-んァ-ヶ一-龥]", "", base)
    if len(base) >= 8:
        return base[:48]
    h = hashlib.sha256(base.encode()).hexdigest()[:8]
    return f"mgmt-{h}"


_DEFAULT_LIST_PATH = LIST_PATH
LEDGER_KIND = "mgmt"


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
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {
        "settings": {},
        "vendors": [],
    }


def save_list(data: dict[str, Any], path: Path | None = None) -> None:
    if ledger_db_mode(path):
        from jarvis_vendor_ledger_store import save

        save(LEDGER_KIND, data)
        return
    if path is None and LIST_PATH == _DEFAULT_LIST_PATH and not LIST_PATH.is_file():
        # YAML 台帳は廃止（2026-12-09）。env 無しで見本から作り直すと、表と別の台帳ができる
        raise RuntimeError(
            "管理会社の台帳は Supabase が正本。JARVIS_VENDOR_LEDGER_BACKEND=supabase "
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


def _cell(row: tuple[Any, ...], idx: int) -> str:
    if idx < 0 or idx >= len(row):
        return ""
    val = row[idx]
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    return str(val).strip().replace("\n", " ")


def _mark_true(val: str) -> bool:
    s = (val or "").strip()
    return s in ("〇", "○", "有り", "あり", "有", "OK", "ok", "1", "True", "true")


def _status_hint_from_notes(notes: str) -> str:
    n = notes or ""
    if "戸別管理不可" in n or "戸建て管理不可" in n:
        return "skip"
    if "問い合わせ中→OK" in n or "戸別管理問い合わせ中→OK" in n or "管理OK" in n:
        return "replied"
    if "問い合わせ中" in n:
        return "contacted"
    return "pending"


def _status_from_excel_contact(
    *,
    notes: str,
    method: str,
    date_cell: str,
    flyer: str,
    photo: str,
    reply: str,
    result: str,
    memo: str,
) -> str:
    """備考＋方法/日付/チラシ送付/回答など。既アプローチは pending にしない。"""
    status = _status_hint_from_notes(notes)
    if "不可" in notes or "不可" in result:
        return "skip"
    if status in ("replied", "skip"):
        return status
    if any(k in result for k in ("一般仲介", "募集する", "反響", "OK", "可")) and "不可" not in result:
        return "replied"
    if any(str(x or "").strip() for x in (method, date_cell, flyer, photo, reply, result, memo)):
        return "contacted"
    return status


def import_mgmt_xlsx(
    path: Path,
    *,
    dry_run: bool,
    merge: bool = True,
) -> dict[str, Any]:
    try:
        import openpyxl
    except ImportError as exc:
        raise SystemExit("openpyxl required for --import-xlsx") from exc

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    # G2 が運用正本（方法・日付・チラシ送付あり）
    if "G2" in wb.sheetnames:
        sheet_name = "G2"
    elif "一覧" in wb.sheetnames:
        sheet_name = "一覧"
    else:
        sheet_name = wb.sheetnames[0]
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    # header row: find row with 会社名
    header_i = 0
    for i, r in enumerate(rows[:10]):
        cells = [str(c or "") for c in (r or ())]
        if any("会社名" in c for c in cells):
            header_i = i
            break
    header = rows[header_i] if rows else ()
    col = {str(h or "").replace("\n", ""): i for i, h in enumerate(header)}

    def idx(*names: str) -> int:
        for n in names:
            if n in col:
                return col[n]
            for k, i in col.items():
                if n in k:
                    return i
        return -1

    i_no = idx("No.")
    i_pref = idx("県")
    i_city = idx("市")
    i_sta = idx("駅")
    i_name = idx("会社名")
    i_area = idx("物件エリア")
    i_url = idx("URL")
    i_notes = idx("備考")
    i_buy = idx("購入")
    i_lease = idx("賃貸仲介")
    i_mgmt = idx("賃貸管理")
    i_repair = idx("修繕")
    i_sale = idx("売却査定")
    i_kodate_ok = idx("戸建管理OK", "戸別管理")
    i_vacancy_ok = idx("空室メール可")
    i_lane = idx("物件レーン", "レーン")
    i_form = idx("問い合わせフォーム")
    i_mail = idx("mail", "個別メール")
    i_tel = idx("tel")
    i_result = idx("問い合わせ結果")
    i_method = idx("方法")
    i_date = idx("日付")
    i_flyer = idx("募集チラシ")
    i_photo = idx("部屋写真")
    i_reply = idx("回答有無")
    i_memo = idx("登録作業状況", "メモ欄")

    existing = load_list() if merge else {"settings": {}, "vendors": []}
    by_id = vendor_index(existing)
    by_name = {
        str(v.get("name") or "").strip(): v
        for v in (existing.get("vendors") or [])
        if isinstance(v, dict) and v.get("name")
    }
    added = 0
    updated = 0
    skipped = 0

    for r in rows[header_i + 1 :]:
        if not r:
            continue
        name = _cell(r, i_name)
        if not name or name in ("記入例", "会社名", "〇〇"):
            continue
        # skip title-ish / placeholder
        if name == "管理会社一覧" or "〇〇" in name:
            continue
        url = _cell(r, i_url)
        if "〇〇" in url or url in ("〇〇",):
            continue
        pref = _cell(r, i_pref)
        city = _cell(r, i_city)
        station = _cell(r, i_sta)
        prop_area = _cell(r, i_area)
        area = " ".join(x for x in (pref, city, station) if x).strip()
        url = _cell(r, i_url)
        if url and not url.startswith("http"):
            url = f"https://{url}"
        notes = _cell(r, i_notes)
        result = _cell(r, i_result)
        method = _cell(r, i_method)
        date_raw = r[i_date] if i_date >= 0 and i_date < len(r) else None
        date_cell = str(date_raw)[:10] if date_raw not in (None, "") else ""
        flyer = _cell(r, i_flyer)
        photo = _cell(r, i_photo)
        reply = _cell(r, i_reply)
        memo = _cell(r, i_memo)
        services = {
            "buy": _mark_true(_cell(r, i_buy)),
            "lease_broker": _mark_true(_cell(r, i_lease)),
            "lease_mgmt": _mark_true(_cell(r, i_mgmt)),
            "repair": _mark_true(_cell(r, i_repair)),
            "sale_appraisal": _mark_true(_cell(r, i_sale)),
            "kodate_mgmt_ok": _mark_true(_cell(r, i_kodate_ok)),
        }
        form = _cell(r, i_form)
        contact_url = url if form in ("有り", "あり", "〇", "○") else url
        email = _cell(r, i_mail)
        phone = _cell(r, i_tel)
        no = _cell(r, i_no)
        vid = slug_id(name, city or pref)
        if no.isdigit():
            vid = f"mgmt-{int(no):03d}-{slug_id(name, '')[5:20]}"

        status = _status_from_excel_contact(
            notes=notes,
            method=method,
            date_cell=date_cell,
            flyer=flyer,
            photo=photo,
            reply=reply,
            result=result,
            memo=memo,
        )

        vac_cell = _cell(r, i_vacancy_ok)
        vacancy_ok: bool | None
        if vac_cell in ("不可", "NG", "ng", "×", "x", "FALSE", "false", "0"):
            vacancy_ok = False
        elif _mark_true(vac_cell) or vac_cell in ("可", "OK"):
            vacancy_ok = True
        else:
            vacancy_ok = None
            if status == "replied" and "不可" not in notes and "不可" not in result:
                vacancy_ok = True
            elif status == "skip":
                vacancy_ok = False

        contact_bits = []
        if method:
            contact_bits.append(f"方法:{method}")
        if date_cell:
            contact_bits.append(f"日付:{date_cell}")
        if flyer:
            contact_bits.append("チラシ送付済")
        if photo:
            contact_bits.append("写真送付済")
        if reply:
            contact_bits.append(f"回答:{reply}")
        note_extra = " / ".join(contact_bits)
        notes_out = f"{notes} | {note_extra}".strip(" |") if note_extra else notes

        lane = infer_property_lane(
            property_area=prop_area,
            city=city,
            notes=notes_out,
            explicit=_cell(r, i_lane),
        )

        row: dict[str, Any] = {
            "id": vid,
            "name": name,
            "area": area or prop_area,
            "prefecture": f"{pref}県" if pref and not pref.endswith("県") else pref,
            "city": city,
            "station": station,
            "property_area": prop_area,
            "property_lane": lane,
            "url": url,
            "contact_url": contact_url,
            "channel": "web_form" if url else "phone",
            "contact_email": email if "@" in email else "",
            "phone": phone,
            "status": status if status in STATUSES else "pending",
            "vacancy_listing_ok": vacancy_ok,
            "precheck_sent_at": "",
            "source": "mgmt_xlsx",
            "notes": notes_out,
            "last_result": result,
            "services": services,
            "discovered_at": now_iso()[:10],
            "contacted_at": "",
            "replied_at": "",
            "alive_checked_at": "",
            "alive_status": "unknown",
            "alive_method": "",
            "alive_note": "",
            "alive_due_days": 180,
        }
        if status == "contacted":
            row["contacted_at"] = date_cell or now_iso()[:10]
            row["precheck_sent_at"] = row["contacted_at"]
        if status == "replied":
            row["replied_at"] = date_cell or now_iso()[:10]
            row["contacted_at"] = date_cell or now_iso()[:10]
            row["precheck_sent_at"] = row["contacted_at"]

        ensure_alive_fields(row, kind="mgmt")
        ensure_precheck_fields(row)

        prev = by_id.get(vid) or by_name.get(name)
        if prev:
            for k in (
                "status",
                "contacted_at",
                "replied_at",
                "precheck_sent_at",
                "vacancy_listing_ok",
                "property_lane",
                "alive_checked_at",
                "alive_status",
                "alive_method",
                "alive_note",
                "last_result",
            ):
                if k in (
                    "alive_checked_at",
                    "alive_status",
                    "alive_method",
                    "alive_note",
                ) and prev.get(k):
                    row[k] = prev[k]
                elif k == "vacancy_listing_ok" and prev.get("vacancy_listing_ok") is not None:
                    if row.get("vacancy_listing_ok") is None:
                        row[k] = prev[k]
                elif k == "property_lane" and prev.get("property_lane") in (
                    "midori_caramel",
                    "both",
                ):
                    # 緑区シード等の手動レーンを維持
                    row[k] = prev[k]
                elif k == "status":
                    # Excel が接触済みなら pending を上書き。手動 skip/invalid は維持
                    if prev.get("status") in ("skip", "invalid") and status == "pending":
                        row["status"] = prev["status"]
                    elif status in ("contacted", "replied", "skip"):
                        row["status"] = status
                    elif prev.get("status") in ("contacted", "replied", "skip", "invalid"):
                        row["status"] = prev["status"]
                elif k in ("contacted_at", "replied_at", "precheck_sent_at"):
                    if status in ("contacted", "replied") and row.get(k):
                        pass  # Excel 日付を優先
                    elif prev.get(k):
                        row[k] = prev[k]
                elif k == "last_result" and prev.get("last_result") and not result:
                    row["last_result"] = prev["last_result"]
            row["id"] = prev["id"]
            if str(prev.get("source") or "").startswith("midori"):
                row["source"] = prev["source"]
            by_id[row["id"]] = row
            updated += 1
        else:
            by_id[vid] = row
            added += 1

    vendors = list(by_id.values())
    vendors.sort(key=lambda v: str(v.get("id") or ""))
    settings = existing.get("settings") or {}
    settings.setdefault("daily_outreach_limit", 2)
    settings.setdefault("alive_due_days", 180)
    settings.setdefault("source_xlsx", str(path))
    out_data = {"settings": settings, "vendors": vendors}
    result = {
        "ok": True,
        "sheet": sheet_name,
        "path": str(path),
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "total": len(vendors),
        "dry_run": dry_run,
    }
    if not dry_run:
        save_list(out_data)
    return result


def summary() -> dict[str, Any]:
    data = load_list()
    vendors = [v for v in (data.get("vendors") or []) if isinstance(v, dict)]
    counts: dict[str, int] = {}
    by_lane: dict[str, int] = {}
    alive_ok_n = 0
    vacancy_ok_n = 0
    for v in vendors:
        ensure_alive_fields(v, kind="mgmt")
        ensure_precheck_fields(v)
        st = str(v.get("status") or "pending")
        counts[st] = counts.get(st, 0) + 1
        lane = str(v.get("property_lane") or "kita_shiga")
        by_lane[lane] = by_lane.get(lane, 0) + 1
        if is_alive_ok(v, kind="mgmt"):
            alive_ok_n += 1
        if v.get("vacancy_listing_ok") is True:
            vacancy_ok_n += 1
    return {
        "ok": True,
        "total": len(vendors),
        "by_status": counts,
        "by_lane": by_lane,
        "alive_ok": alive_ok_n,
        "vacancy_listing_ok": vacancy_ok_n,
        "yaml_exists": LIST_PATH.is_file(),
        "settings": data.get("settings") or {},
        "share_urls": load_share_urls(),
    }


def route_key(v: dict[str, Any]) -> str:
    """問合せ経路の同一性（host + path）。S2 の系列重複ルールと同じ粒度。"""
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


def email_domain(v: dict[str, Any]) -> str:
    """会社ドメインのメールだけ返す（フリーメールは重複判定に使わない）。"""
    addr = str(v.get("contact_email") or "").strip().lower()
    if "@" not in addr:
        return ""
    dom = addr.rsplit("@", 1)[1]
    return "" if dom in FREE_MAIL_DOMAINS else dom


def is_contacted(v: dict[str, Any]) -> bool:
    if str(v.get("status") or "") in CONTACTED_STATUSES:
        return True
    return bool(
        str(v.get("contacted_at") or "").strip()
        or str(v.get("precheck_sent_at") or "").strip()
    )


def name_area_key(v: dict[str, Any]) -> str:
    """社名＋所在の同一性（空白・記号ゆれを除く）。経路が違っても同じ店舗なら同じキー。"""
    name = re.sub(r"[\s　・･\-－ー（）()「」]", "", str(v.get("name") or "")).lower()
    area = re.sub(r"[\s　]", "", str(v.get("area") or ""))
    if not name or not area:
        return ""
    return f"name:{name}|{area}"


def duplicate_contact_reason(
    v: dict[str, Any], vendors: list[dict[str, Any]], *, contacted_only: bool = False
) -> str:
    """同じ会社・同じ窓口に二重で送らないための理由（無ければ空）。"""
    rk = route_key(v)
    dom = email_domain(v)
    addr = str(v.get("contact_email") or "").strip().lower()
    nk = name_area_key(v)
    if not rk and not dom and not addr and not nk:
        return ""
    for o in vendors:
        if o is v:
            continue
        if contacted_only and not is_contacted(o):
            continue
        oname = str(o.get("name") or o.get("id") or "")
        # 台帳の重複行（電話・面談で接触済の同じ店が、フォーム行として別に残る）
        if nk and name_area_key(o) == nk:
            return f"同じ会社・同じ店舗に接触済（{oname}）"
        if rk and route_key(o) == rk:
            return f"同一問合せ先（{oname}）"
        if addr and addr == str(o.get("contact_email") or "").strip().lower():
            return f"同一メールアドレス（{oname}）"
        if dom and email_domain(o) == dom:
            return f"同一メールドメイン（{oname}）"
    return ""


def _lane_match(v: dict[str, Any], lane: str) -> bool:
    pl = str(v.get("property_lane") or "kita_shiga")
    if lane == "both":
        return True
    return pl == lane or pl == "both"


def next_pending(
    *,
    limit: int,
    balanced: bool = False,
    lane: str | None = None,
    stats: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    data = load_list()
    vendors = [v for v in (data.get("vendors") or []) if isinstance(v, dict)]
    pending: list[dict[str, Any]] = []
    for v in vendors:
        if str(v.get("status") or "pending") not in ("pending", "discovered"):
            continue
        ensure_alive_fields(v, kind="mgmt")
        ensure_precheck_fields(v)
        if lane and not _lane_match(v, lane):
            continue
        pending.append(v)
    # S9 はメール／フォームでしか送らない（自動電話は禁止）。台帳順のままだと緑区の先頭が
    # 電話のみの会社で埋まり、--next に送れる相手が出ず止まっていた（2026-10-24）。送れる行を先に
    pending.sort(key=lambda v: 0 if str(v.get("channel") or "") in ("email", "web_form") else 1)

    # 二重送信ガード: 送信済みの同一問合せ先／同一会社ドメインと、今回の同バッチ内の重複を除く
    contacted = [v for v in vendors if is_contacted(v)]
    skipped: dict[str, str] = {}
    kept: list[dict[str, Any]] = []
    seen_routes: set[str] = set()
    seen_domains: set[str] = set()
    seen_emails: set[str] = set()
    for v in pending:
        why = duplicate_contact_reason(v, contacted, contacted_only=True)
        rk = route_key(v)
        dom = email_domain(v)
        addr = str(v.get("contact_email") or "").strip().lower()
        if not why and rk and rk in seen_routes:
            why = "同一問合せ先（今回の別候補）"
        if not why and addr and addr in seen_emails:
            why = "同一メールアドレス（今回の別候補）"
        if not why and dom and dom in seen_domains:
            why = "同一メールドメイン（今回の別候補）"
        if why:
            skipped[str(v.get("id") or v.get("name") or "")] = why
            continue
        if rk:
            seen_routes.add(rk)
        if dom:
            seen_domains.add(dom)
        if addr:
            seen_emails.add(addr)
        kept.append(v)
    pending = kept
    if stats is not None:
        stats["skipped_duplicates"] = skipped
        stats["skipped_count"] = len(skipped)

    share = load_share_urls()
    try:
        owner_phone = private_config.owner_mobile()
    except private_config.PrivateConfigError as e:
        print(f"# {e}", file=sys.stderr)
        owner_phone = ""
    owner = owner_name()
    texts = lane_texts()

    def enrich(v: dict[str, Any]) -> dict[str, Any]:
        pl = str(v.get("property_lane") or "kita_shiga")
        prop_url = share.get(pl if pl != "both" else "kita_shiga") or ""
        if pl == "both":
            prop_url = share.get("kita_shiga") or share.get("midori_caramel") or ""
        return {
            **normalize_vendor_urls(v),
            "contact_route": route_key(v),
            "precheck": {
                "area_phrase": (texts.get(pl) or texts["kita_shiga"])["area_phrase"],
                "property_folder_url": prop_url,
                "common_folder_url": share.get("common") or "",
                "owner_phone": owner_phone,
                "subject": precheck_subject(pl, owner, texts),
            },
        }

    if not balanced or limit < 2 or lane:
        return [enrich(v) for v in pending[:limit]]

    kita_ex = [v for v in pending if v.get("property_lane") == "kita_shiga"]
    midori_ex = [v for v in pending if v.get("property_lane") == "midori_caramel"]
    both = [v for v in pending if v.get("property_lane") == "both"]
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    for pool in (kita_ex, midori_ex):
        for v in pool:
            vid = str(v.get("id"))
            if vid in used:
                continue
            out.append(enrich(v))
            used.add(vid)
            break
        if len(out) >= limit:
            break
    for v in both + kita_ex + midori_ex + pending:
        if len(out) >= limit:
            break
        vid = str(v.get("id"))
        if vid in used:
            continue
        out.append(enrich(v))
        used.add(vid)
    return out


def vacancy_eligible(*, lane: str | None = None) -> list[dict[str, Any]]:
    data = load_list()
    out: list[dict[str, Any]] = []
    for v in data.get("vendors") or []:
        if not isinstance(v, dict):
            continue
        ensure_precheck_fields(v)
        if v.get("vacancy_listing_ok") is not True:
            continue
        if lane and not _lane_match(v, lane):
            continue
        out.append(v)
    return out


def mark_vendor(
    vid: str,
    *,
    status: str,
    note: str = "",
    result: str = "",
    vacancy_listing_ok: str | None = None,
    kodate_mgmt_ok: str | None = None,
    property_lane: str | None = None,
    at: str | None = None,
    dry_run: bool,
) -> dict[str, Any]:
    if status not in STATUSES:
        return {"ok": False, "error": f"invalid status: {status}"}
    if at and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", at):
        return {"ok": False, "error": f"invalid --at (YYYY-MM-DD): {at}"}
    if ledger_db_mode():
        from jarvis_kurashift_vendor_list import mark_via_record

        extra = {
            "at": at or "",
            "result": result,
            "vacancy_listing_ok": vacancy_listing_ok or "",
            "kodate_mgmt_ok": kodate_mgmt_ok or "",
            "property_lane": property_lane if property_lane in LANES else "",
        }
        return mark_via_record("mgmt", vid, status=status, note=note, extra=extra, dry_run=dry_run)
    data = load_list()
    by_id = vendor_index(data)
    v = by_id.get(vid)
    if not v:
        return {"ok": False, "error": f"vendor not found: {vid}"}
    today = today_jst()
    if at:
        # 送信証跡の日付で記録する（実行日とずれる後追い反映用）
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", at):
            return {"ok": False, "error": f"invalid --at (YYYY-MM-DD): {at}"}
        today = at
    v["status"] = status
    if note:
        v["notes"] = note if not v.get("notes") else f"{v['notes']} | {note}"
    if result:
        v["last_result"] = result
    if status == "contacted":
        v["contacted_at"] = today
        v["precheck_sent_at"] = today
    if status == "replied":
        v["replied_at"] = today
        v["contacted_at"] = v.get("contacted_at") or today
    if vacancy_listing_ok is not None and vacancy_listing_ok != "":
        s = str(vacancy_listing_ok).strip().lower()
        if s in ("true", "1", "ok", "yes", "可"):
            v["vacancy_listing_ok"] = True
        elif s in ("false", "0", "ng", "no", "不可"):
            v["vacancy_listing_ok"] = False
            if status == "replied":
                v["status"] = "skip"
        elif s in ("null", "none", "-"):
            v["vacancy_listing_ok"] = None
    if kodate_mgmt_ok is not None and kodate_mgmt_ok != "":
        services = v.get("services") if isinstance(v.get("services"), dict) else {}
        s = str(kodate_mgmt_ok).strip().lower()
        services["kodate_mgmt_ok"] = s in ("true", "1", "ok", "yes", "可")
        v["services"] = services
    if property_lane and property_lane in LANES:
        v["property_lane"] = property_lane
    v["updated_at"] = now_iso()
    ensure_alive_fields(v, kind="mgmt")
    ensure_precheck_fields(v)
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
    if st not in ("ok", "fail", "unknown"):
        return {"ok": False, "error": f"invalid alive_status: {alive_status}"}
    data = load_list()
    by_id = vendor_index(data)
    v = by_id.get(vid)
    if not v:
        return {"ok": False, "error": f"vendor not found: {vid}"}
    mark_alive_fields(v, status=st, method=method, note=note, kind="mgmt")
    if not dry_run:
        save_list(data)
    return {
        "ok": True,
        "vendor": v,
        "alive_effective": effective_alive_status(v, kind="mgmt"),
        "dry_run": dry_run,
    }


def merge_append(
    vendors: list[Any], *, dry_run: bool, path: Path | None = None
) -> dict[str, Any]:
    data = load_list(path)
    by_id = vendor_index(data)
    added = 0
    for raw in vendors:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        vid = str(raw.get("id") or "").strip() or slug_id(
            name, str(raw.get("area") or "")
        )
        if vid in by_id:
            continue
        row = {
            "id": vid,
            "name": name,
            "area": raw.get("area") or "",
            "prefecture": raw.get("prefecture") or "",
            "city": raw.get("city") or "",
            "station": raw.get("station") or "",
            "property_area": raw.get("property_area") or "",
            "property_lane": raw.get("property_lane")
            or infer_property_lane(
                property_area=str(raw.get("property_area") or ""),
                city=str(raw.get("city") or ""),
                notes=str(raw.get("notes") or ""),
            ),
            "url": raw.get("url") or "",
            "contact_url": raw.get("contact_url") or raw.get("url") or "",
            "channel": raw.get("channel") or "web_form",
            "contact_email": raw.get("contact_email") or "",
            "phone": raw.get("phone") or "",
            "status": raw.get("status") or "discovered",
            "vacancy_listing_ok": raw.get("vacancy_listing_ok", None),
            "precheck_sent_at": "",
            "source": raw.get("source") or "grok_discovery",
            "notes": raw.get("notes") or "",
            "services": raw.get("services") or {},
            "discovered_at": raw.get("discovered_at") or now_iso()[:10],
            "contacted_at": "",
            "replied_at": "",
            "last_result": "",
            "alive_due_days": 180,
        }
        ensure_alive_fields(row, kind="mgmt")
        ensure_precheck_fields(row)
        by_id[vid] = row
        added += 1
    data["vendors"] = list(by_id.values())
    if not dry_run:
        save_list(data, path)
    return {"ok": True, "added": added, "total": len(data["vendors"]), "dry_run": dry_run}


def backfill_lanes(*, dry_run: bool) -> dict[str, Any]:
    """既存 YAML に property_lane / vacancy_listing_ok を埋める。"""
    data = load_list()
    n = 0
    for v in data.get("vendors") or []:
        if not isinstance(v, dict):
            continue
        before = v.get("property_lane")
        ensure_precheck_fields(v)
        if v.get("property_lane") != before or "vacancy_listing_ok" not in v:
            n += 1
        # 緑区補強: 名前にキャラメル関連は midori（現状リストは北区中心）
        notes = str(v.get("notes") or "")
        if "緑区" in notes or "キャラメル" in notes:
            v["property_lane"] = "midori_caramel"
    if not dry_run:
        save_list(data)
    return {"ok": True, "touched": n, "total": len(data.get("vendors") or []), "dry_run": dry_run}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--import-xlsx", metavar="PATH", nargs="?", const=str(default_xlsx()))
    ap.add_argument("--merge", action="store_true", default=True)
    ap.add_argument("--no-merge", action="store_true")
    ap.add_argument("--next", type=int, default=0)
    ap.add_argument("--balanced", action="store_true", help="北区1+緑区1 を優先")
    ap.add_argument("--lane", default="", help="kita_shiga|midori_caramel|both")
    ap.add_argument("--vacancy-eligible", action="store_true")
    ap.add_argument("--backfill-lanes", action="store_true")
    ap.add_argument("--mark", metavar="ID")
    ap.add_argument("--status", default="contacted")
    ap.add_argument("--note", default="")
    ap.add_argument("--at", default="", help="--mark の日付（YYYY-MM-DD・既定は今日 JST）")
    ap.add_argument("--result", default="")
    ap.add_argument("--vacancy-listing-ok", default="")
    ap.add_argument("--kodate-mgmt-ok", default="")
    ap.add_argument("--property-lane", default="")
    ap.add_argument("--mark-alive", metavar="ID")
    ap.add_argument("--alive-status", default="ok")
    ap.add_argument("--alive-method", default="phone")
    ap.add_argument("--alive-queue", action="store_true")
    ap.add_argument("--limit", type=int, default=2)
    ap.add_argument("--merge-append", metavar="PATH")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    merge = not args.no_merge

    if args.backfill_lanes:
        out = backfill_lanes(dry_run=args.dry_run)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.vacancy_eligible:
        items = vacancy_eligible(lane=args.lane or None)
        print(
            json.dumps(
                {"ok": True, "count": len(items), "lane": args.lane or "all", "vendors": items},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.alive_queue:
        data = load_list()
        vendors = [v for v in (data.get("vendors") or []) if isinstance(v, dict)]
        items = build_alive_queue(vendors, kind="mgmt", limit=max(1, args.limit))
        print(
            json.dumps(
                {
                    "ok": True,
                    "kind": "mgmt",
                    "count": len(items),
                    "vendors": [
                        {
                            "id": v.get("id"),
                            "name": v.get("name"),
                            "phone": v.get("phone"),
                            "url": v.get("url"),
                            "property_lane": v.get("property_lane"),
                            "alive_status": v.get("alive_status"),
                            "alive_effective": effective_alive_status(v, kind="mgmt"),
                        }
                        for v in items
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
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

    if args.import_xlsx:
        out = import_mgmt_xlsx(
            Path(args.import_xlsx), dry_run=args.dry_run, merge=merge
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print(f"MGMT_VENDOR_LIST_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return 0

    if args.merge_append:
        raw = yaml.safe_load(Path(args.merge_append).read_text(encoding="utf-8")) or {}
        vendors = raw.get("vendors") if isinstance(raw, dict) else raw
        if not isinstance(vendors, list):
            print(json.dumps({"ok": False, "error": "no vendors"}, ensure_ascii=False))
            return 1
        out = merge_append(vendors, dry_run=args.dry_run)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.mark:
        out = mark_vendor(
            args.mark,
            status=args.status,
            note=args.note,
            result=args.result,
            vacancy_listing_ok=args.vacancy_listing_ok or None,
            kodate_mgmt_ok=args.kodate_mgmt_ok or None,
            property_lane=args.property_lane or None,
            at=args.at or None,
            dry_run=args.dry_run,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1

    if args.next > 0:
        stats: dict[str, Any] = {}
        items = next_pending(
            limit=args.next,
            balanced=bool(args.balanced),
            lane=args.lane or None,
            stats=stats,
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "count": len(items),
                    "balanced": bool(args.balanced),
                    "lane": args.lane or None,
                    "skipped_duplicates": stats.get("skipped_duplicates") or {},
                    "vendors": items,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    out = summary()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    # 台帳が変わったら GHA 見守り用 Secret へ追従（dry-run・GHA 内では何もしない）
    from jarvis_vendor_list_secret_sync import run_with_secret_sync

    raise SystemExit(run_with_secret_sync(main, LIST_PATH, "KURASHIFT_MGMT_VENDOR_LIST_B64"))

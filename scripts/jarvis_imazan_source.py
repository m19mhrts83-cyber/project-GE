#!/usr/bin/env python3
"""借入残高チェッカー（イマザン）の元データを、Drive のファイルIDで読むだけで取る。

何をする:
  1. Drive の元データ（JSON）を **ファイルID** で取る（名前では探さない）。drive.readonly だけ。書き込みはしない。
  2. 取るたびに、中身の写しと sha256 を非公開の置き場（IMAZAN_SNAPSHOT_DIR）に残し、manifest.jsonl に1行足す。
  3. 形を確かめる。想定と違う時は止めて知らせる（終了コード 3）。知らせには「最後の良い写し」と
     「最終同期日」と「古い」の印を出す。良い写しの指し先（last_good.json）は動かさない。
  4. --diff の時は、借入IDの対応表（IMAZAN_ID_MAP_PATH）で本番表の行と結び、違いの一覧を出す。
     本番表・イマザン・loans.json のどれも書き換えない。

引数:
  --check        設定とファイルの有無だけ確かめる（Drive にもつながない）
  --fetch        Drive から取って写しを残し、形を確かめる（既定）
  --snapshot P   Drive ではなく手元の写し P を確かめる（テスト・やり直し用。写しは残さない）
  --diff         取った（または --snapshot の）データと本番表の違いの一覧を出す
  --table-json P 本番表の行（JSON の配列）を P から読む。無ければ Supabase を SELECT だけで読む
  --json         結果を JSON で出す

出力: 標準出力に要約。最後の行は "IMAZAN_RESULT:{...}"（ok・sha256・stale・last_good など）。
終了コード: 0=成功 / 2=設定・取得の失敗 / 3=形が想定と違う（止めた）。

必要な設定（環境変数。値はログに出さない。型は config/personal.example.env）:
  IMAZAN_DRIVE_FILE_ID      元データの Drive ファイルID（必須）
  IMAZAN_DRIVE_TOKEN_PATH   Drive を読む OAuth トークン（drive.readonly が入った物）。
                            無ければ LOAN_TRACKER_DRIVE_TOKEN_PATH を使う
  IMAZAN_SNAPSHOT_DIR       写しの置き場（既定 ~/.jarvis_reports/imazan_snapshots。リポの外・非公開）
  IMAZAN_ID_MAP_PATH        借入IDの対応表（JSON・非公開）。型は config/imazan_id_map.example.json
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY   --diff で --table-json が無い時だけ（SELECT だけ）

画面と同じ計算（imazan_schedule）:
  イマザンの画面の返済予定表と同じ決まりで回ごとに計算する（5年ルール・125%ルール・休日のずらし・初回の日割・
  ボーナス・実績の行からの計算し直し。決まりの一覧は imazan_schedule の上の注記）。2027-01-02 に画面の残高と
  1円まで合うことを確かめた。知らない設定の値がある借入は「計算できない」として扱う。

違いの一覧の月額と残高:
  月額は本番表の今の月額と、画面の「比べる日より後に来る回の返済額」を比べる。当初の額（standardMonthlyPayment）は
  比べず imazan_info に添える。ボーナス併用・元金均等（毎月の額を一つで表せない）、本番表の金利の種類が文の書き方で
  固定/変動に読めない行は not_compared に入れる（違いにしない）。
  残高は画面と同じ「比べる日までに来た最後の回の後の残高」。計算できない借入は not_compared。

対応表の scope:
  imazan      イマザンと結ぶ行（既定）。対応先が無ければ警告
  asset_side  イマザンの外・資産の側で出す行（保険の契約者貸付など）。イマザンに無くても警告にしない

テスト: scripts/tests/test_imazan_source.py（通信なし・架空のデータだけ）
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

FILE_ID_ENV = "IMAZAN_DRIVE_FILE_ID"
TOKEN_ENV = "IMAZAN_DRIVE_TOKEN_PATH"
TOKEN_FALLBACK_ENV = "LOAN_TRACKER_DRIVE_TOKEN_PATH"
SNAPSHOT_DIR_ENV = "IMAZAN_SNAPSHOT_DIR"
ID_MAP_ENV = "IMAZAN_ID_MAP_PATH"
DEFAULT_SNAPSHOT_DIR = Path("~/.jarvis_reports/imazan_snapshots")
DRIVE_READONLY = ["https://www.googleapis.com/auth/drive.readonly"]
TABLE = "kurashift_loan_tracker_loans"
SECRET_ENVS = ("JARVIS_SUPABASE_SERVICE_ROLE_KEY", "JARVIS_SUPABASE_URL", FILE_ID_ENV)

# ---- 形（この形から外れたら止める） ----------------------------------------------------------
TOP_REQUIRED = {"version": (int,), "loans": (list,)}
LOAN_REQUIRED = {
    "id": (str,),
    "name": (str,),
    "principal": (int, float),
    "startDate": (str,),
    "firstPaymentDate": (str,),
    "paymentDay": (int,),
    "totalPayments": (int,),
    "repaymentType": (str,),
    "ratePeriods": (list,),
}
REPAYMENT_TYPES = ("equal_payment", "equal_principal")
RATE_TYPES = ("fixed", "variable")
DATE_KEYS = ("startDate", "firstPaymentDate")


class ShapeError(ValueError):
    """元データの形が想定と違う。"""


def jst_today() -> date:
    """今日（日本時間）。画面の「今日まで」と同じ日付。"""
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Tokyo")).date()


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def _get(env: Optional[Mapping[str, str]], key: str) -> str:
    return (_env(env).get(key) or "").strip()


def redact(text: str, env: Optional[Mapping[str, str]] = None) -> str:
    for k in SECRET_ENVS:
        v = _get(env, k)
        if v and len(v) >= 6:
            text = text.replace(v, f"<{k}>")
    return text


def snapshot_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, SNAPSHOT_DIR_ENV)
    return (Path(raw) if raw else DEFAULT_SNAPSHOT_DIR).expanduser()


def token_path(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    raw = _get(env, TOKEN_ENV) or _get(env, TOKEN_FALLBACK_ENV)
    first = raw.split(",")[0].strip() if raw else ""
    return Path(first).expanduser() if first else None


def _is_date(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        date.fromisoformat(v[:10])
    except ValueError:
        return False
    return True


def validate_shape(payload: Any) -> list:
    """形の誤りを文字で返す（空なら良い）。知らない欄が増えただけなら誤りにしない。"""
    errs: list = []
    if not isinstance(payload, dict):
        return ["一番外が JSON のオブジェクトではない"]
    for k, types in TOP_REQUIRED.items():
        if k not in payload:
            errs.append(f"一番外に {k} が無い")
        elif isinstance(payload[k], bool) or not isinstance(payload[k], types):
            errs.append(f"一番外の {k} の型が違う")
    loans = payload.get("loans")
    if not isinstance(loans, list):
        return errs
    seen: set = set()
    for i, loan in enumerate(loans):
        where = f"loans[{i}]"
        if not isinstance(loan, dict):
            errs.append(f"{where} がオブジェクトではない")
            continue
        for k, types in LOAN_REQUIRED.items():
            if k not in loan:
                errs.append(f"{where} に {k} が無い")
            elif isinstance(loan[k], bool) or not isinstance(loan[k], types):
                errs.append(f"{where}.{k} の型が違う")
        lid = loan.get("id")
        if isinstance(lid, str):
            if lid in seen:
                errs.append(f"{where}.id が重なっている")
            seen.add(lid)
        for k in DATE_KEYS:
            if k in loan and not _is_date(loan[k]):
                errs.append(f"{where}.{k} が日付でない")
        if loan.get("repaymentType") not in REPAYMENT_TYPES and "repaymentType" in loan:
            errs.append(f"{where}.repaymentType が知らない値")
        if "rateType" in loan and loan["rateType"] not in RATE_TYPES:
            errs.append(f"{where}.rateType が知らない値")
        periods = loan.get("ratePeriods")
        if isinstance(periods, list):
            if not periods:
                errs.append(f"{where}.ratePeriods が空")
            for j, p in enumerate(periods):
                if not isinstance(p, dict) or not _is_date(p.get("effectiveFrom")) or not isinstance(
                    p.get("annualRatePercent"), (int, float)
                ) or isinstance(p.get("annualRatePercent"), bool):
                    errs.append(f"{where}.ratePeriods[{j}] の形が違う")
    return errs


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


# ---- 写しと manifest ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def read_last_good(sdir: Path) -> Optional[dict]:
    p = sdir / "last_good.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def record_snapshot(
    raw: bytes,
    sdir: Path,
    *,
    meta: Optional[Mapping[str, Any]] = None,
    fetched_at: Optional[str] = None,
) -> dict:
    """写しを残して形を確かめ、manifest に1行足す。良い時だけ last_good.json を進める。"""
    fetched_at = fetched_at or _now()
    sdir.mkdir(parents=True, exist_ok=True)
    prev = read_last_good(sdir)
    try:
        os.chmod(sdir, 0o700)
    except OSError:
        pass
    digest = sha256_hex(raw)
    stamp = fetched_at.replace("-", "").replace(":", "")
    path = sdir / f"{stamp}_{digest[:12]}.json"
    path.write_bytes(raw)
    _private(path)
    try:
        payload = json.loads(raw.decode("utf-8"))
        errs = validate_shape(payload)
    except (UnicodeDecodeError, ValueError):
        payload, errs = None, ["JSON として読めない"]
    entry = {
        "fetched_at": fetched_at,
        "sha256": digest,
        "path": path.name,
        "ok": not errs,
        "errors": errs[:20],
        "data_version": payload.get("version") if isinstance(payload, dict) else None,
        "data_updated_at": payload.get("updatedAt") if isinstance(payload, dict) else None,
        "drive_modified_time": (meta or {}).get("modifiedTime"),
        "drive_version": (meta or {}).get("version"),
        # 最後の良い写しから中身が変わったか（値を変えた写しの印）
        "changed_since_last_good": prev is None or prev.get("sha256") != digest,
    }
    manifest = sdir / "manifest.jsonl"
    with manifest.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    _private(manifest)
    if not errs:
        good = sdir / "last_good.json"
        good.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
        _private(good)
    return {"entry": entry, "payload": payload if not errs else None, "last_good": read_last_good(sdir)}


def stop_notice(errors: list, last_good: Optional[dict]) -> dict:
    """形が違う時の知らせ。最後の良い写しと最終同期日を添え、古い印を付ける。"""
    if last_good:
        msg = (
            f"イマザンの元データの形が想定と違うので止めた（{len(errors)}件）。"
            f"最後の良い写し: {last_good.get('path')}（sha256 {str(last_good.get('sha256'))[:12]}）・"
            f"最終同期日: {last_good.get('fetched_at')}。画面の値はこの日より古い。"
        )
    else:
        msg = f"イマザンの元データの形が想定と違うので止めた（{len(errors)}件）。良い写しはまだ無い。"
    return {
        "ok": False,
        "stale": True,
        "reason": "shape_changed",
        "errors": errors[:20],
        "last_good": (last_good or {}).get("path"),
        "last_good_sha256": (last_good or {}).get("sha256"),
        "last_synced_at": (last_good or {}).get("fetched_at"),
        "message": msg,
    }


# ---- Drive（読むだけ） ---------------------------------------------------------------------------
def drive_service(path: Path) -> Any:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    # 取り直すアクセストークンを drive.readonly に絞る
    creds = Credentials.from_authorized_user_file(str(path), scopes=DRIVE_READONLY)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def fetch_by_id(svc: Any, file_id: str) -> tuple:
    """ファイルIDで中身とメタデータを取る（get と get_media だけ。書く API は呼ばない）。"""
    import io

    from googleapiclient.http import MediaIoBaseDownload

    meta = svc.files().get(fileId=file_id, fields="id,mimeType,modifiedTime,version,size,trashed").execute()
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, svc.files().get_media(fileId=file_id))
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue(), meta


# ---- 対応表と違いの一覧 ---------------------------------------------------------------------------
def load_id_map(path: Path) -> list:
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError("対応表に entries（配列）が無い")
    out = []
    for e in entries:
        scope = e.get("scope") or "imazan"
        if scope not in ("imazan", "asset_side"):
            raise ValueError(f"対応表の scope が知らない値: {scope}")
        row = {"table_id": e.get("table_id"), "imazan_id": e.get("imazan_id"), "scope": scope}
        if e.get("balance_hold"):
            # 残高を書かない印（理由の文字か true）。同期は残高の列をそのままにし、not_computed に出す
            row["balance_hold"] = e["balance_hold"] if isinstance(e["balance_hold"], str) else "止める一覧にある"
        out.append(row)
    return out


def rate_at(loan: Mapping[str, Any], on: date) -> Optional[float]:
    periods = sorted(
        (p for p in loan.get("ratePeriods") or [] if isinstance(p, dict)), key=lambda p: str(p.get("effectiveFrom"))
    )
    cur = None
    for p in periods:
        if str(p.get("effectiveFrom"))[:10] <= on.isoformat():
            cur = p.get("annualRatePercent")
    if cur is None and periods:
        cur = periods[0].get("annualRatePercent")
    return float(cur) if cur is not None else None


def payoff_date(loan: Mapping[str, Any]) -> Optional[str]:
    try:
        first = date.fromisoformat(str(loan["firstPaymentDate"])[:10])
        n = int(loan["totalPayments"])
    except (KeyError, TypeError, ValueError):
        return None
    months = first.month - 1 + n - 1
    return f"{first.year + months // 12:04d}-{months % 12 + 1:02d}"


def _payment_date(first: date, k: int, day: int) -> date:
    months = first.month - 1 + k
    y, m = first.year + months // 12, months % 12 + 1
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def _annuity(balance: float, annual_pct: float, periods: int) -> int:
    """元利均等の毎回の額（円未満切り捨て）。"""
    if periods <= 0:
        return 0
    r = annual_pct / 1200
    if r == 0:
        return int(math.floor(balance / periods))
    return int(math.floor(balance * r / (1 - (1 + r) ** -periods)))


# ---- イマザンの画面と同じ返済予定表の計算 ---------------------------------------------------------
# イマザンの画面（公開されている画面の計算）と同じ決まりで回ごとに計算する。2027-01-02 に画面の残高と
# 1円まで合うことを確かめた。決まり:
#   - 約定日は初回日から毎月 paymentDay（0 は末日）。holidayShift が next_business / previous_business の時は
#     土日と下の祝日の表でずらす（ずらした日が返済日。金利は名目の約定日で見る）。
#   - 月利は 年利÷12 を 1e-10 の桁で rounding.monthlyRate に丸める。利息は 残高×月利 を rounding.interest で丸める。
#   - 初回は accrueInterestToFirstPayment の時、開始日〜初回の日数の日割利息と月利の利息の大きい方。増えた分は
#     返済額に足す（元金は増えない）。
#   - 元利均等の毎回の額（paymentRecalcRule）:
#       none            金利が変わった回ごとに、その時の残高と残りの回数で計算し直す（5年・125%ルールなし）
#       five_year       1回目と61回目・121回目…だけ計算し直す。その間は額を変えず、元金＝額−利息
#       one_twenty_five 金利が変わった回に計算し直し、前の額の125%（四捨五入）までに抑える
#       both            five_year の回だけ計算し直し、前の額の125%までに抑える
#     1回目は standardMonthlyPayment があればその額。実績の行の次の回は、金利が当初のまま（none）か
#     ルールがある時は standardMonthlyPayment、そうでなければ実績の残高から計算し直す。
#   - 元金均等は 残高÷残り回数 を rounding.principal で丸める。
#   - ボーナス併用は、bonusMonths の月に bonusPeriods の額（その日に効いている額）を元金に足す。
#   - 実績の行（actualPayments）はその回の値をそのまま使い、次の回はその残高から続ける。
# 欄が無い時は、画面で新しく借入を作る時の既定（丸めは全部切り捨て・365日・ずらさない・none・初回日割あり）。
_FIXED_HOLIDAYS = ((1, 1), (2, 11), (2, 23), (4, 29), (5, 3), (5, 4), (5, 5), (8, 11), (11, 3), (11, 23), (12, 31))
_MOVING_HOLIDAYS = (
    "2020-01-13 2020-07-23 2020-09-21 2020-07-24 2021-01-11 2021-07-22 2021-09-20 2021-07-23 2022-01-10 2022-07-18 "
    "2022-09-19 2022-07-23 2023-01-09 2023-07-17 2023-09-18 2023-07-23 2024-01-08 2024-07-15 2024-09-16 2024-07-23 "
    "2025-01-13 2025-02-24 2025-04-29 2025-05-06 2025-07-21 2025-09-15 2025-11-24 2026-01-12 2026-07-20 2026-09-21 "
    "2027-01-11 2027-07-19 2027-09-20 2028-01-10 2028-07-17 2028-09-18 2029-01-08 2029-07-23 2029-09-17 2030-01-14 "
    "2030-07-15 2030-09-16 2031-01-13 2031-07-21 2031-09-15 2032-01-12 2032-07-19 2032-09-20 2033-01-10 2033-07-18 "
    "2033-09-19 2034-01-09 2034-07-17 2034-09-18 2035-01-08 2035-07-16 2035-09-17 2020-03-20 2020-09-22 2021-03-20 "
    "2021-09-23 2022-03-21 2022-09-23 2023-03-21 2023-09-23 2024-03-20 2024-09-22 2025-03-20 2025-09-23 2026-03-20 "
    "2026-09-23 2027-03-21 2027-09-23 2028-03-20 2028-09-22 2029-03-20 2029-09-23 2030-03-20 2030-09-23 2031-03-21 "
    "2031-09-23 2032-03-20 2032-09-22 2033-03-21 2033-09-23 2034-03-20 2034-09-23 2035-03-21 2035-09-23"
).split()
# 画面の祝日の表（2015〜2035 年。画面と同じ日だけ。表に無い年は土日だけずらす）
IMAZAN_HOLIDAYS = frozenset(
    [date(y, m, d) for y in range(2015, 2036) for m, d in _FIXED_HOLIDAYS] + [date.fromisoformat(s) for s in _MOVING_HOLIDAYS]
)
IMAZAN_DEFAULTS: dict = {
    "rounding": {"monthlyRate": "floor", "interest": "floor", "principal": "floor", "payment": "floor"},
    "dayCountBasis": 365,
    "holidayShift": "none",
    "paymentRecalcRule": "none",
    "accrueInterestToFirstPayment": True,
    "roundPrincipalSeparately": False,
    "standardMonthlyPayment": 0,
    "bonusEnabled": False,
    "bonusMonths": [6, 12],
    "bonusPeriods": [{"effectiveFrom": "", "amount": 0}],
    "bonusPaymentAmount": 0,
}
ROUND_MODES = ("floor", "ceil", "round")
HOLIDAY_SHIFTS = ("none", "next_business", "previous_business")
RECALC_RULES = ("none", "five_year", "one_twenty_five", "both")


def _round(x: float, mode: str) -> int:
    if mode == "floor":
        return int(math.floor(x))
    if mode == "ceil":
        return int(math.ceil(x))
    return int(math.floor(x + 0.5))  # 画面の四捨五入（.5 は大きい方へ）


def _imazan_next_month(d: date, day: int) -> date:
    y, m = d.year + d.month // 12, d.month % 12 + 1
    last = calendar.monthrange(y, m)[1]
    return date(y, m, last if day == 0 else min(day, last))


def _shift_business(d: date, mode: str) -> date:
    if mode == "none":
        return d
    step = -1 if mode == "previous_business" else 1
    for _ in range(14):
        if d.weekday() < 5 and d not in IMAZAN_HOLIDAYS:
            break
        d = date.fromordinal(d.toordinal() + step)
    return d


def imazan_rate_at(loan: Mapping[str, Any], on: str) -> float:
    """画面と同じ金利の選び方（on は YYYY-MM-DD）。最初の期間より前の日は最初の期間の金利。"""
    first = str(loan.get("firstPaymentDate") or "")[:10]
    periods = [
        p for p in loan.get("ratePeriods") or []
        if isinstance(p, dict) and (p.get("effectiveFrom") or (p.get("annualRatePercent") or 0) > 0)
    ]
    periods.sort(key=lambda p: str(p.get("effectiveFrom") or ""))
    if not periods:
        return 0.0
    rate = float(periods[0].get("annualRatePercent") or 0)
    for i, p in enumerate(periods):
        start = str(p.get("effectiveFrom") or "")[:10] or (first if i == 0 else "")
        if start and on >= start:
            rate = float(p.get("annualRatePercent") or 0)
    return rate


def _bonus_at(loan: Mapping[str, Any], on: str) -> int:
    if not loan.get("bonusEnabled"):
        return 0
    if int(on[5:7]) not in [int(m) for m in loan.get("bonusMonths") or []]:
        return 0
    base = str(loan.get("firstPaymentDate") or loan.get("startDate") or "")[:10]
    periods = list(loan.get("bonusPeriods") or []) or [{"effectiveFrom": base, "amount": loan.get("bonusPaymentAmount") or 0}]
    periods = [p for p in periods if isinstance(p, dict) and (p.get("effectiveFrom") or (p.get("amount") or 0) > 0)]
    periods.sort(key=lambda p: str(p.get("effectiveFrom") or ""))
    amount = 0
    for i, p in enumerate(periods):
        start = str(p.get("effectiveFrom") or "")[:10] or (base if i == 0 else "")
        if start and on >= start:
            amount = p.get("amount") or 0
    return amount if amount > 0 else 0


def _annuity_imazan(balance: float, periods: int, monthly_rate: float, mode: str) -> int:
    if periods <= 0:
        return 0
    if monthly_rate <= 0:
        return _round(balance / periods, mode)
    a = (1 + monthly_rate) ** periods
    return _round(balance * monthly_rate * a / (a - 1), mode)


def _with_defaults(loan: Mapping[str, Any]) -> dict:
    out = dict(IMAZAN_DEFAULTS)
    out.update({k: v for k, v in loan.items() if v is not None})
    rounding = dict(IMAZAN_DEFAULTS["rounding"])
    rounding.update(loan.get("rounding") or {})
    out["rounding"] = rounding
    return out


def not_computable_reason(loan: Mapping[str, Any]) -> Optional[str]:
    """画面と同じ計算ができない借入なら理由を返す（知らない設定の値・欠けた欄）。"""
    x = _with_defaults(loan)
    if x.get("repaymentType") not in REPAYMENT_TYPES:
        return "返済方法が知らない値"
    if any(x["rounding"].get(k) not in ROUND_MODES for k in ("monthlyRate", "interest", "principal", "payment")):
        return "丸め方が知らない値"
    if x.get("holidayShift") not in HOLIDAY_SHIFTS:
        return "休日のずらし方が知らない値"
    if x.get("paymentRecalcRule") not in RECALC_RULES:
        return "返済額の見直しの決まりが知らない値"
    try:
        date.fromisoformat(str(x["firstPaymentDate"])[:10])
        int(x["totalPayments"])
        float(x["principal"])
        float(x["dayCountBasis"])
    except (KeyError, TypeError, ValueError):
        return "初回日・回数・元金・日数の基準が読めない"
    if not x.get("ratePeriods"):
        return "金利の期間が無い"
    return None


def imazan_schedule(loan: Mapping[str, Any]) -> list:
    """画面と同じ返済予定表（回ごとの dict の並び）。計算できない借入は ValueError。

    各回: number・date（返済日）・nominal_date（名目の約定日）・payment（ボーナスを含む額）・
    base_payment（ボーナスを除く額）・principal・interest・balance（その回の後の残高）・rate・source（actual/calculated）
    """
    reason = not_computable_reason(loan)
    if reason:
        raise ValueError(reason)
    x = _with_defaults(loan)
    rnd = x["rounding"]
    basis = float(x["dayCountBasis"])
    rule = x["paymentRecalcRule"]
    five = rule in ("five_year", "both")
    cap = rule in ("one_twenty_five", "both")
    total = max(0, min(int(math.floor(float(x["totalPayments"]))), 600))
    first = date.fromisoformat(str(x["firstPaymentDate"])[:10])
    first_s = first.isoformat()
    day = int(x.get("paymentDay") or 0)
    nominal = []
    d = first
    for _ in range(total):
        nominal.append(d)
        d = _imazan_next_month(d, day)
    shifted = [_shift_business(n, x["holidayShift"]) for n in nominal]
    actual = {}
    for a in x.get("actualPayments") or []:
        if isinstance(a, dict) and a.get("paymentNumber") is not None:
            actual[int(a["paymentNumber"])] = a
    std = float(x.get("standardMonthlyPayment") or 0)
    start = str(x.get("startDate") or "")[:10]
    equal_payment = x["repaymentType"] == "equal_payment"
    balance = float(x["principal"])
    rows: list = []
    payment: Optional[float] = None  # 元利均等の毎回の額
    prev_base: Optional[float] = None  # 前の回の額（ボーナスを除く）
    prev_rate: Optional[float] = None

    def principal_part(amount: float, interest: float, bal: float, last: bool) -> float:
        if last:
            return bal
        p = amount - interest
        if x.get("roundPrincipalSeparately"):
            p = _round(p, rnd["principal"])
        return bal if p > bal else (0 if p < 0 else p)

    for i in range(total):
        no = i + 1
        pay_s, nom_s = shifted[i].isoformat(), nominal[i].isoformat()
        a = actual.get(no)
        if a is not None:
            rate = imazan_rate_at(x, nom_s)
            rows.append({
                "number": no, "date": str(a.get("paymentDate") or pay_s)[:10], "nominal_date": nom_s,
                "payment": a.get("totalPayment"), "base_payment": a.get("totalPayment"), "principal": a.get("principal"),
                "interest": a.get("interest"), "balance": a.get("balanceAfter"), "rate": rate, "source": "actual",
            })
            balance = float(a.get("balanceAfter") or 0)
            payment, prev_base, prev_rate = None, a.get("totalPayment"), rate
            continue
        remaining = total - i
        rate = imazan_rate_at(x, nom_s)
        monthly = _round(((basis / 12) * (rate / 100 / basis)) * 1e10, rnd["monthlyRate"]) / 1e10
        rate_changed = prev_rate is not None and rate != prev_rate
        recalc_month = five and (no == 1 or (no - 1) % 60 == 0)
        if equal_payment:
            if (recalc_month if five else rate_changed):
                if no == 1 and std > 0:
                    payment = std
                else:
                    t = _annuity_imazan(balance, remaining, monthly, rnd["payment"])
                    if recalc_month and cap:
                        ref = prev_base if prev_base is not None else payment
                        if ref is not None:
                            t = min(t, _round(1.25 * float(ref), "round"))
                    elif rate_changed and cap and not five and prev_base is not None:
                        t = min(t, _round(1.25 * float(prev_base), "round"))
                    payment = t
            elif payment is None:
                keep_std = std > 0 and not rate_changed and (rule != "none" or rate == imazan_rate_at(x, first_s))
                payment = std if ((no == 1 and std > 0) or keep_std) else _annuity_imazan(balance, remaining, monthly, rnd["payment"])
        fixed_amount = five and not recalc_month
        interest = _round(balance * monthly, rnd["interest"])
        if no == 1 and x.get("accrueInterestToFirstPayment") and start:
            days = max(0, (shifted[i] - date.fromisoformat(start)).days)
            if days > 0:
                interest = max(interest, _round(balance * (rate / 100 / basis) * days, rnd["interest"]))
        last = no == total
        if equal_payment:
            t = payment if payment is not None else _annuity_imazan(balance, remaining, monthly, rnd["payment"])
            if no == 1 and x.get("accrueInterestToFirstPayment"):
                extra = max(0, interest - _round(balance * monthly, rnd["interest"]))
                amount = _round(t + extra, rnd["payment"])
            else:
                amount = t
            if fixed_amount:
                amount = t
                principal = t - interest
                if last:
                    principal = balance
                    amount = principal + interest
                elif principal > balance:
                    principal = balance
                elif principal < 0:
                    principal = 0
            else:
                principal = principal_part(amount, interest, balance, last)
                amount = principal + interest
        else:
            principal = _round(balance / remaining, rnd["principal"])
            if last:
                principal = balance
            amount = _round(principal + interest, rnd["payment"])
            if no == 1 and x.get("accrueInterestToFirstPayment"):
                extra = max(0, interest - _round(balance * monthly, rnd["interest"]))
                amount = _round(amount + extra, rnd["payment"])
                principal = principal_part(amount, interest, balance, last)
        base = amount
        bonus = _bonus_at(x, pay_s)
        bonus = _round(bonus, rnd["payment"]) if bonus > 0 else 0
        if bonus > 0 and not last:
            add = min(bonus, max(0, balance - principal))
            principal += add
            amount = _round(amount + add, rnd["payment"])
        elif bonus > 0 and last:
            add = min(bonus, max(0, balance - principal))
            if add > 0:
                principal += add
                amount = principal + interest
        after = max(0, balance - principal)
        rows.append({
            "number": no, "date": pay_s, "nominal_date": nom_s, "payment": amount, "base_payment": base,
            "principal": principal, "interest": interest, "balance": after, "rate": rate, "source": "calculated",
            "includes_bonus": bonus > 0,
        })
        balance = after
        prev_base, prev_rate = base, rate
        if balance <= 0:
            break
    return rows


def computed_balance(loan: Mapping[str, Any], on: date) -> dict:
    """画面と同じ「その日までに来た最後の回の後の残高」。計算できない時は balance=None と reason。

    返す鍵: balance・as_of・last_payment_number・last_payment_date・last_actual_date（実績の最終日）・reason
    """
    out: dict = {"balance": None, "as_of": on.isoformat(), "last_payment_number": None, "last_payment_date": None,
                 "last_actual_date": None, "reason": None}
    try:
        rows = imazan_schedule(loan)
    except (ValueError, TypeError, KeyError, ZeroDivisionError, OverflowError) as e:
        out["reason"] = str(e) or type(e).__name__
        return out
    actual_dates = [str(r["date"]) for r in rows if r["source"] == "actual"]
    out["last_actual_date"] = max(actual_dates) if actual_dates else None
    bal = float(loan.get("principal") or 0)
    for r in rows:
        if str(r["date"]) <= on.isoformat():
            bal = float(r["balance"])
            out["last_payment_number"], out["last_payment_date"] = r["number"], str(r["date"])
        else:
            break
    out["balance"] = bal
    return out


def next_payment(loan: Mapping[str, Any], on: date) -> dict:
    """比べる日より後に来る回の返済額を出す（出せない時は amount=None と reason）。

    画面と同じ返済予定表（imazan_schedule）の、比べる日より後の最初の回の額。paymentRecalcRule の
    5年ルール・125%ルールも画面どおり（none は金利が変わるたびに計算し直す・2027-01-02 画面で確認）。
    ボーナス併用・元金均等は、毎月の額をこの欄一つで表せないので出さない。
    """
    if loan.get("repaymentType") != "equal_payment":
        return {"amount": None, "reason": "元金均等は回ごとに額が変わり、毎回の元金がイマザンの欄に無い"}
    if loan.get("bonusEnabled"):
        return {"amount": None, "reason": "ボーナス併用は毎月の額とボーナス月の額が分かれる"}
    try:
        rows = imazan_schedule(loan)
    except (ValueError, TypeError, KeyError, ZeroDivisionError, OverflowError) as e:
        return {"amount": None, "reason": str(e) or "計算できない"}
    for r in rows:
        if str(r["date"]) > on.isoformat():
            if r["source"] == "actual" or r["base_payment"] is None:
                return {"amount": None, "reason": "次の回が実績の行で、額が入っていない"}
            return {"amount": int(r["base_payment"]), "date": str(r["date"]), "reason": None}
    return {"amount": None, "reason": "比べる日より後の回が無い（完済済み）"}


def imazan_view(loan: Mapping[str, Any], on: date) -> dict:
    """本番表の欄に合わせて、イマザンの値を並べる（比べるためだけ。書き込みには使わない）。

    月額は「比べる日より後に来る回の返済額」（next_payment）。当初の額（standardMonthlyPayment）は
    金利が変わっても変えない欄なので比べず、initial_monthly_payment_jpy として添えるだけ。
    """
    nxt = next_payment(loan, on)
    bal = computed_balance(loan, on)
    initial = loan.get("standardMonthlyPayment")
    return {
        "name": loan.get("name"),
        "lender": loan.get("bankName"),
        "principal_jpy": float(loan["principal"]) if loan.get("principal") is not None else None,
        "rate_pct": rate_at(loan, on),
        "rate_type": loan.get("rateType"),
        "start_date": str(loan.get("startDate"))[:10] if loan.get("startDate") else None,
        "payoff_month": payoff_date(loan),
        "monthly_payment_jpy": float(nxt["amount"]) if nxt["amount"] is not None else None,
        # 残高は画面と同じ「比べる日までに来た最後の回の後の残高」（実績の行があればそこから続ける）
        "balance_jpy": bal["balance"],
        # ここから下は添えるだけ（本番表の欄と比べない）
        "next_payment_date": nxt.get("date"),
        "monthly_not_compared_reason": nxt["reason"],
        "balance_last_payment_date": bal["last_payment_date"],
        "balance_last_actual_date": bal["last_actual_date"],
        "balance_not_computed_reason": bal["reason"],
        "initial_monthly_payment_jpy": float(initial) if isinstance(initial, (int, float)) and not isinstance(initial, bool) else None,
    }


def table_view(row: Mapping[str, Any]) -> dict:
    def f(v: Any) -> Optional[float]:
        try:
            return None if v is None or v == "" else float(v)
        except (TypeError, ValueError):
            return None

    payoff = row.get("payoff_date")
    return {
        "name": row.get("name"),
        "lender": row.get("lender"),
        "principal_jpy": f(row.get("principal_jpy")),
        "rate_pct": f(row.get("rate_pct")),
        "rate_type": row.get("rate_type"),
        "start_date": str(row.get("start_date"))[:10] if row.get("start_date") else None,
        "payoff_month": str(payoff)[:7] if payoff else None,
        "monthly_payment_jpy": f(row.get("monthly_payment_jpy")),
        "balance_jpy": f(row.get("balance_jpy")),
    }


def rate_type_word(v: Any) -> Optional[str]:
    """fixed / variable にそろえる。本番表の「変動（…）」のような書き方は頭の2文字で見る。読み替えられなければ None。"""
    s = str(v).strip()
    if s.startswith("固定") or s == "fixed":
        return "fixed"
    if s.startswith("変動") or s == "variable":
        return "variable"
    return None


# イマザンが値を持たない時は比べない欄（残高は画面と同じ計算ができる時だけ・月額は次回の額が出せる時だけ）
NOT_COMPARED_WHEN_IMAZAN_EMPTY = ("balance_jpy", "monthly_payment_jpy")
# イマザン側の添え物（比べない）
IMAZAN_INFO_KEYS = (
    "next_payment_date",
    "monthly_not_compared_reason",
    "initial_monthly_payment_jpy",
    "balance_last_payment_date",
    "balance_last_actual_date",
    "balance_not_computed_reason",
)


def _same(key: str, a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if key == "rate_type":
        return rate_type_word(a) == rate_type_word(b)
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) < 0.005
        except (TypeError, ValueError):
            return False
    return str(a) == str(b)


def diff_rows(
    payload: Mapping[str, Any], table_rows: list, id_map: list, *, on: Optional[date] = None
) -> dict:
    """対応表で結び、違いの一覧を出す。何も書き換えない。

    片方だけ空の欄は「違い」として出す（埋める人を決めるため）。scope=asset_side の行は
    イマザンに無くても警告にせず、asset_side に数える。
    """
    on = on or jst_today()
    imazan = {str(l.get("id")): l for l in payload.get("loans") or [] if isinstance(l, dict)}
    table = {str(r.get("id")): r for r in table_rows if isinstance(r, dict)}
    mapped_imazan: set = set()
    mapped_table: set = set()
    matched, asset_side, warnings = [], [], []
    for e in id_map:
        tid, iid = e.get("table_id"), e.get("imazan_id")
        if e["scope"] == "asset_side":
            if tid:
                mapped_table.add(str(tid))
            asset_side.append({"table_id": tid, "in_table": str(tid) in table, "note": "イマザンの外・資産の側（意図どおり）"})
            continue
        if tid:
            mapped_table.add(str(tid))
        if iid:
            mapped_imazan.add(str(iid))
        t, i = table.get(str(tid)), imazan.get(str(iid))
        if t is None or i is None:
            warnings.append({
                "kind": "mapped_but_missing",
                "table_id": tid,
                "imazan_id": iid,
                "missing": "本番表" if t is None else "イマザン",
            })
            continue
        tv, iv = table_view(t), imazan_view(i, on)
        skipped = [k for k in NOT_COMPARED_WHEN_IMAZAN_EMPTY if iv[k] is None]
        # 本番表の金利の種類が文の書き方（例「年○%（…）」）で fixed/variable に読めない時は比べない
        if tv["rate_type"] is not None and rate_type_word(tv["rate_type"]) is None:
            skipped.append("rate_type")
        diffs = {
            k: {"imazan": iv[k], "table": tv[k]} for k in tv if k not in skipped and not _same(k, iv[k], tv[k])
        }
        matched.append({
            "table_id": tid,
            "imazan_id": iid,
            "diff": bool(diffs),
            "fields": diffs,
            "not_compared": skipped,
            "imazan_info": {k: iv[k] for k in IMAZAN_INFO_KEYS},
        })
    for tid in sorted(set(table) - mapped_table):
        warnings.append({"kind": "table_only_unmapped", "table_id": tid})
    for iid in sorted(set(imazan) - mapped_imazan):
        warnings.append({"kind": "imazan_only_unmapped", "imazan_id": iid})
    return {
        "compared_on": on.isoformat(),
        "matched": matched,
        "asset_side": asset_side,
        "warnings": warnings,
        "counts": {
            "matched": len(matched),
            "with_diff": sum(1 for m in matched if m["diff"]),
            "asset_side": len(asset_side),
            "warnings": len(warnings),
        },
    }


def to_table_rows(payload: Mapping[str, Any], id_map: list, *, on: Optional[date] = None) -> list:
    """イマザンの借入を本番表の行の形に並べる（同期元の切替の下ごしらえ。ここでは書かない）。

    ID は対応表の table_id を使う（固定ID）。対応表に無い借入はイマザンの ID のまま、
    payload._imazan_unmapped=True を付ける。残高は画面と同じ計算の「比べる日までの残高」（出せなければ空）。
    """
    on = on or jst_today()
    to_table = {str(e["imazan_id"]): e["table_id"] for e in id_map if e.get("imazan_id") and e["scope"] == "imazan"}
    now = datetime.now(timezone.utc).isoformat()
    rows = []
    for loan in payload.get("loans") or []:
        if not isinstance(loan, dict):
            continue
        iid = str(loan.get("id"))
        v = imazan_view(loan, on)
        raw = dict(loan)
        if iid not in to_table:
            raw["_imazan_unmapped"] = True
        monthly = v["monthly_payment_jpy"]
        rows.append({
            "id": str(to_table.get(iid, iid))[:120],
            "name": str(v["name"] or iid)[:200],
            "lender": (str(v["lender"])[:120] if v["lender"] else None),
            "category_major": None,
            "tags": [str(t) for t in (loan.get("categories") or [])][:20],
            "principal_jpy": v["principal_jpy"],
            "balance_jpy": v["balance_jpy"],
            "monthly_payment_jpy": monthly,
            "annual_payment_jpy": monthly * 12 if monthly is not None else None,
            "rate_pct": v["rate_pct"],
            "rate_type": v["rate_type"],
            "start_date": v["start_date"],
            "payoff_date": f"{v['payoff_month']}-01" if v["payoff_month"] else None,
            "payload": raw,
            "synced_at": now,
        })
    return rows


def snapshot_fetched_at(path: Path) -> Optional[str]:
    """写しのファイル名（YYYYmmddTHHMMSSZ_<sha>.json）から取った時刻を読む。読めなければ None。"""
    stamp = path.name.split("_", 1)[0]
    try:
        return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


# ---- 同期の計画（本番表へ書く値を作る。ここでは書かない） -------------------------------------------
# イマザンが持ち主の列。category_major・tags・balance_jpy などは KURASHIFT の持ち物なので書かない
IMAZAN_OWNED_COLUMNS = (
    "name",
    "lender",
    "principal_jpy",
    "rate_pct",
    "rate_type",
    "start_date",
    "payoff_date",
    "monthly_payment_jpy",
    "annual_payment_jpy",
)
# payload の中でイマザン由来の鍵（列と同じ中身の写し・回数・金利の履歴）。note・source・borrower などは残す
IMAZAN_OWNED_PAYLOAD_KEYS = (
    "name",
    "lender",
    "principal",
    "rate",
    "rateType",
    "startDate",
    "payoffDate",
    "monthlyPayment",
    "annualPayment",
    "firstPaymentDate",
    "paymentDay",
    "termMonths",
    "rateHistory",
)
RATE_TYPE_JA = {"fixed": "固定", "variable": "変動"}


def last_payment_date(loan: Mapping[str, Any]) -> Optional[str]:
    try:
        first = date.fromisoformat(str(loan["firstPaymentDate"])[:10])
        n = int(loan["totalPayments"])
        day = int(loan.get("paymentDay") or first.day)
    except (KeyError, TypeError, ValueError):
        return None
    return _payment_date(first, n - 1, day).isoformat()


def _num(v: Any) -> Optional[float]:
    try:
        return None if v is None or v == "" or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def _norm(v: Any) -> Any:
    """整数の float は int に（1000000.0 と 1000000 を同じに扱い、payload にも整数で書く）。"""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, list):
        return [_norm(x) for x in v]
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    return v


def _same_json(a: Any, b: Any) -> bool:
    return json.dumps(_norm(a), ensure_ascii=False, sort_keys=True) == json.dumps(_norm(b), ensure_ascii=False, sort_keys=True)


def _changed(before: Any, after: Any) -> bool:
    if isinstance(before, (int, float)) and isinstance(after, (int, float)) and not isinstance(before, bool):
        return abs(float(before) - float(after)) >= 0.005
    if before is None or after is None:
        return before is not after
    return str(before) != str(after)


def merged_rate_history(loan: Mapping[str, Any], old: Any) -> list:
    """イマザンの金利の期間から rateHistory を作り直す。同じ from の古い行にある他の鍵（根拠など）は残す。"""
    old_by_from = {}
    for h in old if isinstance(old, list) else []:
        if isinstance(h, dict) and h.get("from"):
            old_by_from[str(h["from"])[:10]] = h
    out = []
    for p in sorted((p for p in loan.get("ratePeriods") or [] if isinstance(p, dict)), key=lambda p: str(p.get("effectiveFrom"))):
        start = str(p.get("effectiveFrom"))[:10]
        row = dict(old_by_from.get(start) or {})
        row["from"] = start
        row["rate"] = p.get("annualRatePercent")
        out.append(row)
    return out


def planned_values(loan: Mapping[str, Any], current: Mapping[str, Any], on: date) -> dict:
    """イマザンの借入から、本番表のイマザン持ちの列の「後」の値を作る。出せない列は今の値のまま。"""
    v = imazan_view(loan, on)
    after: dict = {
        "name": v["name"] if v["name"] else current.get("name"),
        "lender": v["lender"] if v["lender"] else current.get("lender"),
        "principal_jpy": v["principal_jpy"] if v["principal_jpy"] is not None else current.get("principal_jpy"),
        "rate_pct": v["rate_pct"] if v["rate_pct"] is not None else current.get("rate_pct"),
        "start_date": v["start_date"] or current.get("start_date"),
        "payoff_date": last_payment_date(loan) or current.get("payoff_date"),
    }
    # 金利の種類: 今の書き方が同じ種類なら書き方ごと残す（「変動（半年見直し）」など）。違う・読めない時だけ書き替える
    word = v["rate_type"] if v["rate_type"] in RATE_TYPE_JA else None
    cur_rt = current.get("rate_type")
    if word is None or (cur_rt is not None and rate_type_word(cur_rt) == word):
        after["rate_type"] = cur_rt
    else:
        after["rate_type"] = RATE_TYPE_JA[word]
    # 月額は次に来る回の額。出せない借入（ボーナス併用・元金均等）は今の値のまま
    monthly = v["monthly_payment_jpy"]
    cur_m, cur_a = _num(current.get("monthly_payment_jpy")), _num(current.get("annual_payment_jpy"))
    after["monthly_payment_jpy"] = monthly if monthly is not None else current.get("monthly_payment_jpy")
    # 年額は、今の年額が月額×12 で作られている時だけ一緒に替える（ボーナス込みの年額は残す）
    derived = cur_a is None or (cur_m is not None and abs(cur_a - cur_m * 12) < 1)
    after["annual_payment_jpy"] = monthly * 12 if (monthly is not None and derived) else current.get("annual_payment_jpy")
    return after


def build_sync_plan(
    payload: Mapping[str, Any],
    table_rows: list,
    id_map: list,
    *,
    sha256: str,
    fetched_at: Optional[str],
    on: Optional[date] = None,
    synced_at: Optional[str] = None,
    hold_balance: Optional[set] = None,
) -> dict:
    """対応表で結んだ行だけ、イマザン持ちの列と payload の鍵を差し替えた「後」の行を作る（書かない）。

    対応表に無い本番表の行・scope=asset_side の行は触らない。イマザンにだけある借入は new_in_imazan に出すだけ。
    残高（balance_jpy）は画面と同じ計算の「on（既定は今日・日本時間）までに来た最後の回の後の残高」で書く。
    payload.balance・payload.asOf も同じ値にし、payload.sync.balance に出どころ・何日時点・実績の最終日を入れる。
    計算できない借入・止める一覧（対応表の balance_hold か hold_balance）の借入は残高を書かず not_computed に出す。
    """
    on = on or jst_today()
    synced_at = synced_at or datetime.now(timezone.utc).isoformat()
    imazan = {str(l.get("id")): l for l in payload.get("loans") or [] if isinstance(l, dict)}
    table = {str(r.get("id")): r for r in table_rows if isinstance(r, dict)}
    mapped_imazan = {str(e["imazan_id"]) for e in id_map if e.get("imazan_id")}
    hold_balance = {str(t) for t in hold_balance or ()}
    plan: dict = {
        "balance_as_of": on.isoformat(),
        "updates": [],
        "balance_checks": [],
        "not_computed": [],
        "new_in_imazan": [],
        "untouched": [],
        "missing": [],
    }
    for e in id_map:
        tid, iid = e.get("table_id"), e.get("imazan_id")
        if e["scope"] != "imazan":
            plan["untouched"].append({"table_id": tid, "reason": "asset_side（イマザンの外・資産の側）"})
            continue
        cur, loan = table.get(str(tid)), imazan.get(str(iid))
        if cur is None or loan is None:
            plan["missing"].append({"table_id": tid, "imazan_id": iid, "missing": "本番表" if cur is None else "イマザン"})
            continue
        after = planned_values(loan, cur, on)
        changes = {k: {"before": cur.get(k), "after": after[k]} for k in IMAZAN_OWNED_COLUMNS if _changed(cur.get(k), after[k])}
        old_payload = cur.get("payload") if isinstance(cur.get("payload"), dict) else {}
        new_payload = dict(old_payload)
        new_payload.update(_norm({
            "name": after["name"],
            "lender": after["lender"],
            "principal": after["principal_jpy"],
            "rate": after["rate_pct"],
            "rateType": after["rate_type"],
            "startDate": after["start_date"],
            "payoffDate": after["payoff_date"],
            "monthlyPayment": after["monthly_payment_jpy"],
            "annualPayment": after["annual_payment_jpy"],
            "firstPaymentDate": str(loan.get("firstPaymentDate"))[:10] if loan.get("firstPaymentDate") else old_payload.get("firstPaymentDate"),
            "paymentDay": loan.get("paymentDay", old_payload.get("paymentDay")),
            "termMonths": loan.get("totalPayments", old_payload.get("termMonths")),
            "rateHistory": merged_rate_history(loan, old_payload.get("rateHistory")),
        }))
        payload_changes = {
            k: {"before": old_payload.get(k), "after": new_payload[k]}
            for k in IMAZAN_OWNED_PAYLOAD_KEYS
            if not _same_json(old_payload.get(k), new_payload[k])
        }
        # 残高: 画面と同じ計算の「今日までの残高」。止める一覧・計算できない借入は書かない
        calc = computed_balance(loan, on)
        hold = e.get("balance_hold") or ("止める一覧（--hold-balance）にある" if str(tid) in hold_balance else None)
        cur_bal = _num(cur.get("balance_jpy"))
        if hold or calc["balance"] is None:
            plan["not_computed"].append({
                "table_id": tid,
                "imazan_id": iid,
                "reason": hold or calc["reason"] or "計算できない",
                "hold": bool(hold),
                "computed": calc["balance"],
                "table": cur_bal,
            })
            balance_mark: dict = {"source": "kurashift_kept", "reason": hold or calc["reason"] or "計算できない"}
        else:
            new_bal = _norm(calc["balance"])
            if _changed(cur.get("balance_jpy"), new_bal):
                changes["balance_jpy"] = {"before": cur.get("balance_jpy"), "after": new_bal}
            for k, v in (("balance", new_bal), ("asOf", calc["as_of"])):
                if not _same_json(old_payload.get(k), v):
                    payload_changes[k] = {"before": old_payload.get(k), "after": v}
                new_payload[k] = v
            balance_mark = {
                "source": "imazan_calc",
                "as_of": calc["as_of"],
                "last_payment_number": calc["last_payment_number"],
                "last_payment_date": calc["last_payment_date"],
                "last_actual_date": calc["last_actual_date"],
            }
            plan["balance_checks"].append({
                "table_id": tid,
                "imazan": calc["balance"],
                "table": cur_bal,
                "same": cur_bal is not None and abs(cur_bal - calc["balance"]) < 0.005,
                "last_payment_date": calc["last_payment_date"],
                "last_actual_date": calc["last_actual_date"],
            })
        # 同期の印（payload.source は KURASHIFT の根拠に使われている行があるので、別の鍵 sync に入れる）
        new_payload["sync"] = {
            "source": "imazan",
            "sha256": sha256,
            "fetched_at": fetched_at,
            "imazan_id": iid,
            "balance": balance_mark,
        }
        values = {k: _norm(after[k]) for k in IMAZAN_OWNED_COLUMNS}
        if balance_mark["source"] == "imazan_calc":
            values["balance_jpy"] = _norm(calc["balance"])
        values["payload"] = new_payload
        values["synced_at"] = synced_at
        plan["updates"].append({
            "table_id": tid,
            "imazan_id": iid,
            "changes": changes,
            "payload_changes": payload_changes,
            "values": values,
        })
    for tid in sorted(set(table) - {str(e.get("table_id")) for e in id_map}):
        plan["untouched"].append({"table_id": tid, "reason": "対応表に無い"})
    for iid in sorted(set(imazan) - mapped_imazan):
        plan["new_in_imazan"].append({"imazan_id": iid, "name": imazan[iid].get("name")})
    return plan


def read_table_rows(path: Optional[Path]) -> list:
    if path:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else data.get("rows") or []
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("--table-json か JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    # SELECT だけ。upsert・update・delete は呼ばない
    return create_client(url, key).table(TABLE).select("*").execute().data or []


# ---- 入口 ----------------------------------------------------------------------------------------
def load_payload(args: argparse.Namespace, env: Optional[Mapping[str, str]] = None) -> tuple:
    """(結果の dict, payload or None, 終了コード)。"""
    sdir = snapshot_dir(env)
    if args.snapshot:
        raw = Path(args.snapshot).expanduser().read_bytes()
        try:
            payload = json.loads(raw.decode("utf-8"))
            errs = validate_shape(payload)
        except (UnicodeDecodeError, ValueError):
            payload, errs = None, ["JSON として読めない"]
        if errs:
            return stop_notice(errs, read_last_good(sdir)), None, 3
        return {
            "ok": True,
            "stale": False,
            "sha256": sha256_hex(raw),
            "source": "snapshot",
            "fetched_at": snapshot_fetched_at(Path(args.snapshot)),
        }, payload, 0
    file_id = _get(env, FILE_ID_ENV)
    tpath = token_path(env)
    if not file_id:
        return {"ok": False, "reason": f"{FILE_ID_ENV} が未設定"}, None, 2
    if not tpath or not tpath.is_file():
        return {"ok": False, "reason": "Drive のトークンが見つからない"}, None, 2
    try:
        raw, meta = fetch_by_id(drive_service(tpath), file_id)
    except Exception as e:  # noqa: BLE001
        last = read_last_good(sdir)
        return {
            "ok": False,
            "stale": True,
            "reason": "fetch_failed",
            "error": redact(f"{type(e).__name__}: {e}", env)[:300],
            "last_good": (last or {}).get("path"),
            "last_synced_at": (last or {}).get("fetched_at"),
        }, None, 2
    if meta.get("trashed"):
        return stop_notice(["元データがゴミ箱にある"], read_last_good(sdir)), None, 3
    rec = record_snapshot(raw, sdir, meta=meta)
    entry = rec["entry"]
    if not entry["ok"]:
        return stop_notice(entry["errors"], rec["last_good"]), None, 3
    return {
        "ok": True,
        "stale": False,
        "sha256": entry["sha256"],
        "fetched_at": entry["fetched_at"],
        "snapshot": entry["path"],
        "data_version": entry["data_version"],
        "drive_modified_time": entry["drive_modified_time"],
        "changed_since_last_good": entry["changed_since_last_good"],
        "source": "drive",
    }, rec["payload"], 0


def check(env: Optional[Mapping[str, str]] = None) -> dict:
    tpath = token_path(env)
    map_raw = _get(env, ID_MAP_ENV)
    sdir = snapshot_dir(env)
    return {
        "file_id_set": bool(_get(env, FILE_ID_ENV)),
        "token_found": bool(tpath and tpath.is_file()),
        "id_map_found": bool(map_raw and Path(map_raw).expanduser().is_file()),
        "snapshot_dir": str(sdir),
        "last_good": (read_last_good(sdir) or {}).get("fetched_at"),
    }


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="イマザンの元データを Drive のファイルIDで読むだけで取る（写し・sha256・形の確認・違いの一覧）")
    ap.add_argument("--check", action="store_true", help="設定とファイルの有無だけ（Drive につながない）")
    ap.add_argument("--fetch", action="store_true", help="Drive から取る（既定）")
    ap.add_argument("--snapshot", help="手元の写しを確かめる（写しは残さない）")
    ap.add_argument("--diff", action="store_true", help="本番表との違いの一覧を出す（書き換えない）")
    ap.add_argument("--table-json", help="本番表の行の JSON（無ければ Supabase を SELECT だけ）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.check:
        info = check()
        print(json.dumps(info, ensure_ascii=False, indent=2))
        print("IMAZAN_RESULT:" + json.dumps({"ok": info["file_id_set"] and info["token_found"], **info}, ensure_ascii=False))
        return 0 if info["file_id_set"] and info["token_found"] else 2

    result, payload, code = load_payload(args)
    if code != 0 or payload is None:
        if result.get("message"):
            print(result["message"], file=sys.stderr)
        print("IMAZAN_RESULT:" + json.dumps(result, ensure_ascii=False))
        return code or 2

    loans = payload.get("loans") or []
    out: dict = {"result": result, "loans": len(loans)}
    if args.diff:
        map_raw = _get(None, ID_MAP_ENV)
        if not map_raw:
            print(f"{ID_MAP_ENV} が未設定（対応表が無いと違いの一覧は出せない）", file=sys.stderr)
            return 2
        id_map = load_id_map(Path(map_raw).expanduser())
        table_rows = read_table_rows(Path(args.table_json).expanduser() if args.table_json else None)
        out["diff"] = diff_rows(payload, table_rows, id_map)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"# イマザン: 借入 {len(loans)} 件・sha256 {str(result.get('sha256'))[:12]}・source {result.get('source')}")
        if "diff" in out:
            c = out["diff"]["counts"]
            print(f"# 違いの一覧: 結んだ {c['matched']}・違いあり {c['with_diff']}・資産の側 {c['asset_side']}・警告 {c['warnings']}")
            for m in out["diff"]["matched"]:
                if m["diff"]:
                    print(f"  - {m['table_id']}: {', '.join(m['fields'])}")
            for w in out["diff"]["warnings"]:
                print(f"  ! {w['kind']}: {w.get('table_id') or w.get('imazan_id')}")
    summary = dict(result)
    if "diff" in out:
        summary["diff_counts"] = out["diff"]["counts"]
    print("IMAZAN_RESULT:" + json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

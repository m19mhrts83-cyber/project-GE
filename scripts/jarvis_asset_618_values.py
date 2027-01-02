"""618: 値の「基準日・種類・貸付控除の前後」と、証券の内訳の分け方（純粋関数だけ。ネット・DB なし）。

手入力の値は、毎週の日付で保存すると古い値が新しく見える。そこで
- portfolio_snapshots.as_of  … 値の基準日（手入力は <名前>_AS_OF。週次の日付は使わない）
- portfolio_snapshots.source … `manual_value`（基準日つきの手入力。旧 `weekly_manual` は基準日不明）
- portfolio_snapshots.note   … 先頭に `kind=…;loan=…;via=…` の目印
に残す。列の追加は要らない。読む側は apps/trade-desk/lib/portfolioSnapshots.ts（目印の形を変える時は両方直す）。
"""
from __future__ import annotations

from datetime import date
import re
from typing import Any, Mapping

MANUAL_SOURCE = "manual_value"
LEGACY_MANUAL_SOURCES = ("weekly_manual", "manual")
MANUAL_STALE_DAYS = 90

KIND_LABEL = {
    "surrender": "解約返戻金",
    "account_value": "積立金",
    "market": "時価",
    "loan_balance": "貸付残高",
    "unknown": "種類 未登録",
}
LOAN_LABEL = {
    "before": "貸付控除前",
    "after": "貸付控除後",
    "none": "貸付なし",
    "unknown": "貸付控除の前後 未登録",
}

# 口座 → 環境変数の名前の前半。金額=_JPY／基準日=_AS_OF／種類=_KIND／貸付控除=_LOAN_BASIS
MANUAL_PREFIX = {
    "prudential_life": "PRUDENTIAL_VALUE",
    "prudential_life_chikage": "PRUDENTIAL_CHIKAGE_VALUE",
    "prudential_life_policy_loan": "PRUDENTIAL_LOAN",
    "prudential_life_chikage_policy_loan": "PRUDENTIAL_CHIKAGE_LOAN",
    "sony_life": "SONYLIFE_VALUE",
    "sony_life_chikage": "SONYLIFE_CHIKAGE_VALUE",
    "sony_life_sovani": "SONYLIFE_SOVANI_VALUE",
    "sony_life_sovani_kids": "SONYLIFE_SOVANI_KIDS_VALUE",
    "sony_life_policy_loan": "SONYLIFE_LOAN",
    "sony_life_chikage_policy_loan": "SONYLIFE_CHIKAGE_LOAN",
}


def _code(raw: str, labels: Mapping[str, str]) -> str | None:
    """コード（surrender 等）でも日本語（解約返戻金 等）でも受ける。空は unknown、知らない語は None。"""
    text = (raw or "").strip()
    if not text:
        return "unknown"
    if text.lower() in labels:
        return text.lower()
    return next((code for code, label in labels.items() if label in (text, "貸付" + text)), None)


def value_note(kind: str, loan: str, via: str, extra: str = "") -> str:
    if kind not in KIND_LABEL or loan not in LOAN_LABEL:
        raise ValueError("unknown value kind")
    tag = f"kind={kind};loan={loan};via={via}"
    return f"{tag} {extra}".strip()


def parse_note(note: str | None) -> dict[str, str]:
    m = re.match(r"kind=(\w+);loan=(\w+);via=(\w+)", note or "")
    if not m or m.group(1) not in KIND_LABEL or m.group(2) not in LOAN_LABEL:
        return {"kind": "unknown", "loan": "unknown"}
    return {"kind": m.group(1), "loan": m.group(2), "via": m.group(3)}


def is_stale(as_of: str | None, today: date, *, days: int = MANUAL_STALE_DAYS) -> bool:
    """基準日が無い・読めない値は古い扱い（新しいと言い切らない）。"""
    try:
        return (today - date.fromisoformat(as_of or "")).days > days
    except ValueError:
        return True


def manual_value(account_id: str, env: Mapping[str, str], today: date) -> dict[str, Any]:
    """手入力の値1件。基準日が無ければ保存対象にしない（status=skipped）。"""
    prefix = MANUAL_PREFIX.get(account_id)
    if not prefix:
        return {"status": "skipped", "reason": f"unknown account {account_id}"}
    raw = (env.get(f"{prefix}_JPY") or "").strip().replace(",", "")
    if not raw:
        return {"status": "skipped", "reason": f"{prefix}_JPY 未設定"}
    try:
        value = int(float(raw))
    except (ValueError, OverflowError):
        return {"status": "error", "reason": f"{prefix}_JPY が数値ではありません"}
    day = (env.get(f"{prefix}_AS_OF") or "").strip()
    if not day:
        return {
            "status": "skipped",
            "stale": True,
            "reason": f"{prefix}_AS_OF 未設定（値の基準日が不明。今日の日付では保存しない）",
        }
    try:
        basis = date.fromisoformat(day)
        if basis.isoformat() != day or basis > today:
            raise ValueError()
    except ValueError:
        return {"status": "error", "reason": f"{prefix}_AS_OF が正しい日付（YYYY-MM-DD・今日以前）ではありません"}
    if account_id.endswith("_policy_loan"):
        kind, loan = "loan_balance", "none"
    else:
        kind = _code(env.get(f"{prefix}_KIND") or "", KIND_LABEL)
        loan = _code(env.get(f"{prefix}_LOAN_BASIS") or "", LOAN_LABEL)
        if kind is None or kind == "loan_balance":
            return {"status": "error", "reason": f"{prefix}_KIND は 解約返戻金／積立金／時価 のどれか"}
        if loan is None:
            return {"status": "error", "reason": f"{prefix}_LOAN_BASIS は 控除前／控除後／貸付なし のどれか"}
    return {
        "status": "ok",
        "value_jpy": value,
        "value_as_of": day,
        "value_kind": kind,
        "loan_basis": loan,
        "stale": is_stale(day, today),
        "source": MANUAL_SOURCE,
        "note": value_note(kind, loan, "manual"),
    }


def axa_value_kind(parser_mode: str) -> str:
    """MyAXA で当たった見出しから種類を決める。積立金は解約返戻金とは限らない。"""
    label = (parser_mode or "").removeprefix("label:")
    if label in ("積立金", "特別勘定残高", "口座価額"):
        return "account_value"
    if label in ("払いもどし", "払戻"):
        return "surrender"
    return "unknown"


def zaim_asset_class(units: int, nav: int, value: int) -> str:
    """Zaim の証券表の1行が個別株か投資信託か。

    投信の基準価額は1万口あたり、株は1株あたりなので、評価額÷（数量×単価）で分かれる（銘柄名は見ない）。
    """
    base = units * nav
    if base <= 0 or value <= 0:
        return "unknown"
    ratio = value / base
    if 0.97 <= ratio <= 1.03:
        return "stock"
    # 少額だと円未満の丸めが効くので、1円の差は許す
    if abs(value - base / 10_000) <= max(1.0, base / 10_000 * 0.03):
        return "fund"
    return "unknown"


def class_totals(funds: list[dict[str, Any]]) -> dict[str, int]:
    out = {"fund_jpy": 0, "stock_jpy": 0, "unknown_jpy": 0}
    for f in funds:
        key = f.get("asset_class")
        out[f"{key if key in ('fund', 'stock') else 'unknown'}_jpy"] += int(f.get("value_jpy") or 0)
    return out

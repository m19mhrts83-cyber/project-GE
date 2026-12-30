#!/usr/bin/env python3
"""
月次レポートの頭に置く「全体の4段」を作る（アイテム729）。

  ① 事業ごと（不動産・AI 顧問・余剰）
  ② 家計の収入だけで家計が足りているか（家計の収入カバー率）
  ③ 事業込みの全体（独立カバー率＝事業の手残り÷家計の支出）
  ④ 目標への道のり（月 CF の目標に対する到達率）

判定は対象月を含む3か月の平均で付ける。賞与は直近12か月の計を12で割って均す。

出力は2つ:
  - 標準出力: #report に貼れる版。信号と率（%・倍・か月・戸数）だけで、円の額は出さない。
  - --private-out: 円の額と式を書いた版。リポの外（~/.jarvis_reports/ など）にだけ書ける。

読む物:
  - Zaim の年度 CSV（scripts/jarvis_finance_metrics.py と同じ置き場。ZAIM_CSV_BASE_DIR で変えられる）
  - --inputs: Zaim から出せない数（月 CF の目標・預金・空室・返済の月額など）を入れる非公開の JSON。
    見本は config/four_stage_inputs.example.json。無い項目は「まだ無い」と出し、0 で埋めない。

使い方:
  python3 scripts/jarvis_four_stage_view.py --month 2026-12 \\
      --inputs ~/.jarvis_reports/cashflow_watch/four_stage_inputs.json \\
      --private-out ~/.jarvis_reports/cashflow_watch/四段_2026-12.md

DB・Slack には触らない（読むのはファイルだけ、書くのは --private-out の1枚だけ）。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CSV = Path(
    "~/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/50_税金,確定申告"
).expanduser()

GOOD, WARN, BAD, NONE = "good", "warn", "bad", "none"
MARK = {GOOD: "🟢", WARN: "🟡", BAD: "🔴", NONE: "⚪"}
WORD = {GOOD: "良い", WARN: "注意", BAD: "悪い", NONE: "まだ無い"}

# 判定の線（比率だけ。円の額は置かない）
LINE_COVER_GOOD = 1.00  # 家計の収入カバー率
LINE_COVER_WARN = 0.90
LINE_DSCR_GOOD = 1.30  # 返済の余力（返済前の手残り÷返済）
LINE_DSCR_WARN = 1.00
LINE_RESERVE_GOOD = 6.0  # 予備の月数
LINE_RESERVE_WARN = 3.0
LINE_DEBT_GOOD = 0.40  # 返済の重さ（全返済÷全収入）
LINE_DEBT_WARN = 0.50
FLAT_PT = 0.02  # 前の3か月との差がこの幅なら「横ばい」

# 生活費に入れない科目（apps/trade-desk/lib/jgbFloat10.ts の isLivingExpense と同じ）
NON_LIVING_PREFIXES = ("19", "21")
NON_LIVING_CODES = {"A", "B", "H", "J", "E", "G"}

GROUPS = (
    "hh_income",  # 家計に入るお金（賞与を除く）
    "hh_bonus",  # 賞与（12で割って均す）
    "living",  # 家計の支出
    "re_income_corp",
    "re_income_pers",
    "re_expense_corp",
    "re_expense_pers",
    "ai_income",
    "ai_expense",
)


# ---------- 月の計算 ----------

def add_months(ym: str, delta: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    n = y * 12 + (m - 1) + delta
    return "%04d-%02d" % (n // 12, n % 12 + 1)


def window(ym: str, months: int, offset: int = 0) -> List[str]:
    """ym から offset か月さかのぼった月を最後にして、months か月ぶん（古い順）"""
    last = add_months(ym, -offset)
    return [add_months(last, -i) for i in range(months - 1, -1, -1)]


# ---------- 科目の分け ----------

def category_code(category: str) -> str:
    """科目名の先頭の区分（β.19F.賃貸経営 → 19F、0.1給与所得 → 0、19.1 家賃収入 → 19）"""
    stripped = re.sub(r"^[\u03b1-\u03c9]\.", "", (category or "").strip())
    return stripped.split(".")[0].strip()


def classify(method: str, category: str, aggregation: str) -> Optional[str]:
    """1行をどの束に入れるか。入れない行は None"""
    if aggregation and aggregation != "常に集計に含める":
        return None
    cat = category or ""
    code = category_code(cat)
    if method == "income":
        if "家賃収入" in cat:
            return "re_income_corp" if "法人" in cat else "re_income_pers"
        if "AIコンサル" in cat:
            return "ai_income"
        if code == "0":
            return "hh_bonus" if "賞与" in cat else "hh_income"
        return None
    if method == "payment":
        if "賃貸経営" in cat:
            return "re_expense_corp" if "法人" in cat else "re_expense_pers"
        if code.startswith("21"):
            return "ai_expense"
        if code in NON_LIVING_CODES or code.startswith(NON_LIVING_PREFIXES):
            return None
        return "living"
    return None


def _yen(v: Any) -> float:
    try:
        return float(str(v or "0").replace(",", "") or 0)
    except ValueError:
        return 0.0


def aggregate_rows(rows: Iterable[Dict[str, str]]) -> Dict[str, Dict[str, float]]:
    """Zaim の CSV の行 → 月ごとの束の計。行が1つでもあった月だけキーになる"""
    out: Dict[str, Dict[str, float]] = {}
    for r in rows:
        d = (r.get("日付") or "").strip()
        if len(d) < 7:
            continue
        ym = d[:7]
        bucket = out.setdefault(ym, defaultdict(float))
        method = (r.get("方法") or "").strip()
        g = classify(method, (r.get("カテゴリ") or "").strip(), (r.get("集計の設定") or "").strip())
        if g is None:
            continue
        amount = _yen(r.get("収入")) if method == "income" else _yen(r.get("支出"))
        if amount > 0:
            bucket[g] += amount
    return out


def load_csv_rows(years: Iterable[int], base: Optional[Path] = None) -> Tuple[List[Dict[str, str]], List[str]]:
    base = Path(base or os.environ.get("ZAIM_CSV_BASE_DIR") or DEFAULT_CSV).expanduser()
    rows: List[Dict[str, str]] = []
    missing: List[str] = []
    for y in sorted(set(years)):
        p = base / ("%d年度" % y) / ("Zaim.%d年度.csv" % y)
        if not p.is_file():
            missing.append(str(y))
            continue
        with p.open(encoding="utf-8-sig", newline="") as f:
            rows.extend(csv.DictReader(f))
    return rows, missing


# ---------- 4段の計算 ----------

def _avg(monthly: Dict[str, Dict[str, float]], months: List[str], key: str) -> Optional[float]:
    """窓の月がすべてそろっている時だけ平均を返す（欠けた月を 0 にしない）"""
    if any(m not in monthly for m in months):
        return None
    return sum(monthly[m].get(key, 0.0) for m in months) / len(months)


def _ratio(num: Optional[float], den: Optional[float]) -> Optional[float]:
    if num is None or den is None or den <= 0:
        return None
    return num / den


def _trend(cur: Optional[float], prev: Optional[float]) -> Optional[str]:
    if cur is None or prev is None:
        return None
    if cur > prev + FLAT_PT:
        return "up"
    if cur < prev - FLAT_PT:
        return "down"
    return "flat"


def window_figures(monthly: Dict[str, Dict[str, float]], months: List[str], bonus_months: List[str]) -> Dict[str, Optional[float]]:
    """ある3か月の窓の月平均（円）。賞与は bonus_months（12か月）の計÷12"""
    f: Dict[str, Optional[float]] = {g: _avg(monthly, months, g) for g in GROUPS if g != "hh_bonus"}
    f["bonus_smoothed"] = _avg(monthly, bonus_months, "hh_bonus")
    base = f["hh_income"]
    # 賞与の12か月がそろわない時は、家計の収入も出さない（均せないため）
    f["hh_income_total"] = None if base is None or f["bonus_smoothed"] is None else base + f["bonus_smoothed"]

    def diff(a: str, b: str) -> Optional[float]:
        return None if f[a] is None or f[b] is None else f[a] - f[b]

    f["re_net_corp"] = diff("re_income_corp", "re_expense_corp")
    f["re_net_pers"] = diff("re_income_pers", "re_expense_pers")
    f["re_net"] = None if f["re_net_corp"] is None or f["re_net_pers"] is None else f["re_net_corp"] + f["re_net_pers"]
    f["ai_net"] = diff("ai_income", "ai_expense")
    f["biz_net"] = None if f["re_net"] is None or f["ai_net"] is None else f["re_net"] + f["ai_net"]
    f["hh_gap"] = diff("hh_income_total", "living")
    f["whole_gap"] = None if f["hh_gap"] is None or f["biz_net"] is None else f["hh_gap"] + f["biz_net"]
    return f


def compute(monthly: Dict[str, Dict[str, float]], month: str, inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    inp = inputs or {}
    cur_m, prev_m = window(month, 3), window(month, 3, offset=3)
    cur = window_figures(monthly, cur_m, window(month, 12))
    prev = window_figures(monthly, prev_m, window(month, 12, offset=3))
    notes: List[str] = []

    def num(key: str) -> Optional[float]:
        v = inp.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    # ---- ① 不動産: 返済の余力＝（手残り＋返済）÷返済
    rental_debt = num("rental_debt_service_monthly_jpy")
    re_net = cur["re_net"]
    dscr = None if re_net is None or not rental_debt else (re_net + rental_debt) / rental_debt
    if re_net is None:
        re_sig = NONE
    elif re_net < 0:
        re_sig = BAD
    elif dscr is None:
        re_sig = WARN
        notes.append("不動産: 返済の月額が未入力なので「良い」は付けていない（プラスでも注意まで）")
    else:
        re_sig = GOOD if dscr >= LINE_DSCR_GOOD else WARN
    vac = inp.get("vacancy_units")
    vac = int(vac) if isinstance(vac, (int, float)) and not isinstance(vac, bool) else None
    if vac is not None and re_sig != NONE:
        if vac >= 2 or (vac >= 1 and inp.get("vacancy_over_60d") is True):
            re_sig = BAD
        elif vac == 1 and re_sig == GOOD:
            re_sig = WARN

    # ---- ① AI 顧問: 3か月の入金÷出費
    ai_cover = _ratio(cur["ai_income"], cur["ai_expense"])
    if cur["ai_net"] is None:
        ai_sig = NONE
    elif inp.get("ai_unpaid_overdue_30d") is True:
        ai_sig = BAD
    elif cur["ai_net"] >= 0:
        ai_sig = GOOD
    else:
        ai_sig = WARN if (cur["ai_income"] or 0) > 0 else BAD

    # ---- ① 余剰: 個人の預金 − 予備（家計の支出6か月分）
    deposit = num("personal_deposit_jpy")
    living12 = _avg(monthly, window(month, 12), "living")
    reserve_months = _ratio(deposit, living12)
    surplus = num("surplus_after_reserve_jpy")
    if surplus is None and deposit is not None and living12 is not None:
        surplus = deposit - LINE_RESERVE_GOOD * living12
    surplus_prev = num("surplus_after_reserve_prev_jpy")
    if surplus is None:
        sp_sig = NONE
    elif surplus >= 0:
        sp_sig = GOOD
    else:
        sp_sig = WARN if surplus_prev is not None and surplus > surplus_prev else BAD
    reserve_fill = None if reserve_months is None else reserve_months / LINE_RESERVE_GOOD

    # ---- ② 家計の収入カバー率
    cover = _ratio(cur["hh_income_total"], cur["living"])
    if cover is None:
        hh_sig = NONE
    else:
        hh_sig = GOOD if cover >= LINE_COVER_GOOD else WARN if cover >= LINE_COVER_WARN else BAD

    # ---- ③ 独立カバー率＝事業の手残り÷家計の支出
    indep = _ratio(cur["biz_net"], cur["living"])
    indep_prev = _ratio(prev["biz_net"], prev["living"])
    tr = _trend(indep, indep_prev)
    if indep is None:
        whole_sig = NONE
    elif indep < 0 or tr == "down":
        whole_sig = BAD
    elif tr == "up" and (cur["whole_gap"] or 0.0) >= 0:
        # 上がっていて、全体の月の過不足もマイナスでない
        whole_sig = GOOD
    else:
        whole_sig = WARN
        if tr is None:
            notes.append("全体: 前の3か月がそろわないので、上がり下がりは見ていない")
    total_debt = num("total_debt_service_monthly_jpy")
    gross_in = None
    if cur["hh_income_total"] is not None and cur["re_income_corp"] is not None and cur["ai_income"] is not None:
        gross_in = cur["hh_income_total"] + cur["re_income_corp"] + (cur["re_income_pers"] or 0.0) + cur["ai_income"]
    debt_weight = _ratio(total_debt, gross_in)

    # ---- ④ 道のり: 月 CF の目標に対する到達率（不動産の手残り÷目標）
    # 目標の額は公開リポに置かない。--inputs の cf_target_jpy から読み、無ければ④は「まだ無い」
    cf_target = num("cf_target_jpy")
    if cf_target is None or cf_target <= 0:
        cf_target = None
        notes.append("道のり: 月 CF の目標（cf_target_jpy）が未入力なので、④は出していない")
    reach = None if re_net is None or cf_target is None else re_net / cf_target
    reach_prev = None if prev["re_net"] is None or cf_target is None else prev["re_net"] / cf_target
    re12 = None
    m12 = window(month, 12)
    if all(m in monthly for m in m12):
        re12 = sum(
            monthly[m].get("re_income_corp", 0) + monthly[m].get("re_income_pers", 0)
            - monthly[m].get("re_expense_corp", 0) - monthly[m].get("re_expense_pers", 0)
            for m in m12
        ) / 12
    reach12 = None if re12 is None or cf_target is None else re12 / cf_target
    rt = _trend(reach, reach_prev)
    if reach is None:
        road_sig = NONE
    elif reach >= 1:
        road_sig = GOOD
    elif reach < 0 or rt == "down":
        road_sig = BAD
    else:
        # 道のりの線（いつまでに目標か）がまだ決まっていないので、目標の手前は注意まで
        road_sig = WARN

    for label, months in (("対象の3か月", cur_m), ("前の3か月", prev_m), ("賞与を均す12か月", m12)):
        lack = [m for m in months if m not in monthly]
        if lack:
            notes.append("%sに明細の無い月がある（%s）。その窓の数は出していない" % (label, "・".join(lack)))

    return {
        "month": month,
        "window": cur_m,
        "prev_window": prev_m,
        "cur": cur,
        "prev": prev,
        "cf_target": cf_target,
        "inputs": inp,
        "notes": notes,
        "stage1": {
            "realestate": {"signal": re_sig, "net": re_net, "dscr": dscr, "vacancy": vac,
                           "big_payments_90d": num("big_payments_90d_jpy"), "rental_debt": rental_debt},
            "ai": {"signal": ai_sig, "cover": ai_cover, "net": cur["ai_net"], "unpaid": num("ai_unpaid_jpy")},
            "surplus": {"signal": sp_sig, "surplus": surplus, "deposit": deposit, "reserve_fill": reserve_fill,
                        "monthly_room": cur["hh_gap"]},
        },
        "stage2": {"signal": hh_sig, "cover": cover, "gap": cur["hh_gap"], "reserve_months": reserve_months,
                   "living12": living12},
        "stage3": {"signal": whole_sig, "indep": indep, "indep_prev": indep_prev, "whole_gap": cur["whole_gap"],
                   "debt_weight": debt_weight, "total_debt": total_debt, "gross_in": gross_in},
        "stage4": {"signal": road_sig, "reach": reach, "reach_prev": reach_prev, "reach12": reach12,
                   "remaining": None if re_net is None or cf_target is None else cf_target - re_net, "re12": re12},
    }


# ---------- 出す形 ----------

def pct(v: Optional[float]) -> str:
    return "まだ無い" if v is None else "%d%%" % round(v * 100)


def times(v: Optional[float]) -> str:
    return "まだ無い" if v is None else "%.2f倍" % v


def months_txt(v: Optional[float]) -> str:
    return "まだ無い" if v is None else "%.1fか月" % v


def yen(v: Optional[float]) -> str:
    """差し引きの数（符号つき）"""
    return "まだ無い" if v is None else "{:+,.0f}円".format(v)


def amt(v: Optional[float]) -> str:
    """額（符号なし）"""
    return "まだ無い" if v is None else "{:,.0f}円".format(v)


def _span(months: List[str]) -> str:
    return "%d〜%d月" % (int(months[0][5:7]), int(months[-1][5:7]))


def render_public(r: Dict[str, Any]) -> str:
    """#report 用。信号と率だけ（円の額は入れない）。5行"""
    s1, s2, s3, s4 = r["stage1"], r["stage2"], r["stage3"], r["stage4"]
    y, m = int(r["month"][:4]), int(r["month"][5:7])
    re_, ai, sp = s1["realestate"], s1["ai"], s1["surplus"]
    vac = "空室まだ無い" if re_["vacancy"] is None else "空室%d戸" % re_["vacancy"]
    lines = [
        "【全体の4段】%d年%d月分（判定は%sの3か月平均・賞与は12で割って均す）" % (y, m, _span(r["window"])),
        ("④道のり %s 月CFの目標がまだ無い" % MARK[NONE]) if r["cf_target"] is None else
        "④道のり %s 月CFの目標の%s（前の3か月 %s・12か月 %s）" % (
            MARK[s4["signal"]], pct(s4["reach"]), pct(s4["reach_prev"]), pct(s4["reach12"])),
        "③全体 %s 独立カバー率%s（前の3か月 %s）・返済の重さ%s" % (
            MARK[s3["signal"]], pct(s3["indep"]), pct(s3["indep_prev"]), pct(s3["debt_weight"])),
        "②家計 %s 家計の収入カバー率%s・予備%s" % (
            MARK[s2["signal"]], pct(s2["cover"]), months_txt(s2["reserve_months"])),
        "①事業 不動産%s 返済の余力%s・%s／AI顧問%s 入金÷出費%s／余剰%s 予備6か月の%s" % (
            MARK[re_["signal"]], times(re_["dscr"]), vac,
            MARK[ai["signal"]], pct(ai["cover"]),
            MARK[sp["signal"]], pct(sp["reserve_fill"])),
    ]
    return "\n".join(lines)


def render_private(r: Dict[str, Any]) -> str:
    """円の額と式を書いた版。リポの外にだけ置く"""
    s1, s2, s3, s4 = r["stage1"], r["stage2"], r["stage3"], r["stage4"]
    c, p = r["cur"], r["prev"]
    re_, ai, sp = s1["realestate"], s1["ai"], s1["surplus"]
    w, pw = _span(r["window"]), _span(r["prev_window"])
    out = [
        "# 全体の4段 %s（実額入り・非公開。公開リポ・PR・Slack に貼らない）" % r["month"],
        "判定は %s の3か月平均。前の3か月は %s。賞与は直近12か月の計÷12。" % (w, pw),
        "",
        "## #report 用（信号と率だけ）",
        "```",
        render_public(r),
        "```",
        "",
        "## ④ 道のり [%s]" % WORD[s4["signal"]],
        "- 月 CF の目標 %s に対し、不動産の手残り（3か月平均）%s → 到達率 %s（前の3か月 %s）" % (
            amt(r["cf_target"]), yen(re_["net"]), pct(s4["reach"]), pct(s4["reach_prev"])),
        "- 目標までの残り %s／12か月平均の手残り %s（到達率 %s）" % (
            amt(s4["remaining"]), yen(s4["re12"]), pct(s4["reach12"])),
        "- 道のりの線（いつまでに目標か）はまだ決まっていない。目標の手前は「注意」まで。",
        "",
        "## ③ 事業込みの全体 [%s]" % WORD[s3["signal"]],
        "- 独立カバー率 %s ＝ 事業の手残り %s ÷ 家計の支出 %s（前の3か月 %s）" % (
            pct(s3["indep"]), yen(c["biz_net"]), amt(c["living"]), pct(s3["indep_prev"])),
        "- 全体の月の過不足 %s ＝ 家計 %s、不動産 %s、AI %s の計（前の3か月 %s）" % (
            yen(s3["whole_gap"]), yen(c["hh_gap"]), yen(c["re_net"]), yen(c["ai_net"]), yen(p["whole_gap"])),
        "- 返済の重さ %s ＝ 全部の返済 %s ÷ 全部の収入 %s" % (
            pct(s3["debt_weight"]), amt(s3["total_debt"]), amt(s3["gross_in"])),
        "- うち法人の手残り %s（法人は別人格。家としての参考）" % yen(c["re_net_corp"]),
        "",
        "## ② 家計の収入だけで家計が足りているか [%s]" % WORD[s2["signal"]],
        "- 家計の収入カバー率 %s ＝ 家計に入るお金 %s ÷ 家計の支出 %s" % (
            pct(s2["cover"]), amt(c["hh_income_total"]), amt(c["living"])),
        "  - 家計に入るお金 ＝ 賞与を除く分 %s ＋ 賞与を均した分 %s（給与・児童手当・太陽光・利息・返金など「0.」の科目すべて）" % (
            amt(c["hh_income"]), amt(c["bonus_smoothed"])),
        "- 家計の月の過不足 %s（前の3か月 %s）" % (yen(s2["gap"]), yen(p["hh_gap"])),
        "- 予備の月数 %s ＝ 個人の預金 %s ÷ 家計の支出の12か月平均 %s" % (
            months_txt(s2["reserve_months"]), amt(sp["deposit"]), amt(s2["living12"])),
        "",
        "## ① 事業ごと",
        "### 不動産 [%s]" % WORD[re_["signal"]],
        "- 返済後の手残り（3か月平均）%s（個人 %s・法人 %s）／前の3か月 %s" % (
            yen(re_["net"]), yen(c["re_net_pers"]), yen(c["re_net_corp"]), yen(p["re_net"])),
        "- 返済の余力 %s ＝（手残り＋返済 %s）÷ 返済" % (times(re_["dscr"]), amt(re_["rental_debt"])),
        "- 空室 %s／90日以内の大きな支払い %s" % (
            "まだ無い" if re_["vacancy"] is None else "%d戸" % re_["vacancy"], amt(re_["big_payments_90d"])),
        "### AI 顧問 [%s]" % WORD[ai["signal"]],
        "- 入金（3か月平均）%s／AI の出費 %s／差引 %s／未入金 %s" % (
            amt(c["ai_income"]), amt(c["ai_expense"]), yen(ai["net"]), amt(ai["unpaid"])),
        "### 余剰 [%s]" % WORD[sp["signal"]],
        "- 予備（家計の支出6か月分）を引いた残高 %s／毎月の余力（②の過不足と同じ数）%s" % (
            yen(sp["surplus"]), yen(sp["monthly_room"])),
        "",
        "## 判定の線",
        "- 不動産: 手残りがマイナス＝悪い。返済の余力 %.1f倍以上＝良い。空室2戸以上か60日超の1戸＝悪い、1戸＝注意まで。" % LINE_DSCR_GOOD,
        "- AI 顧問: 差引が0以上＝良い。マイナスでも入金があれば注意、入金なしか30日超の未入金は悪い。",
        "- 余剰: 0以上＝良い。マイナスで前月より良ければ注意、そうでなければ悪い。",
        "- 家計の収入カバー率: %d%%以上＝良い、%d%%以上＝注意、それより下＝悪い。" % (LINE_COVER_GOOD * 100, LINE_COVER_WARN * 100),
        "- 独立カバー率: 0%未満か前の3か月より下＝悪い。上がって全体の月の過不足が0以上＝良い。ほか（横ばい±2ポイントなど）＝注意。",
        "- 道のり: 目標に届いた＝良い。マイナスか前の3か月より下＝悪い。ほかは注意。",
    ]
    if r["notes"]:
        out += ["", "## 未確認・出していない数"] + ["- " + n for n in r["notes"]]
    return "\n".join(out) + "\n"


# ---------- 入口 ----------

def load_inputs(path: Optional[str]) -> Dict[str, Any]:
    if not path:
        return {}
    p = Path(path).expanduser()
    if not p.is_file():
        raise SystemExit("--inputs のファイルが読めません: %s" % p)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("--inputs は JSON のオブジェクトにしてください")
    return data


def safe_private_path(path: str) -> Path:
    """円の額を書く先は、リポの外だけ"""
    p = Path(path).expanduser().resolve()
    try:
        p.relative_to(REPO.resolve())
    except ValueError:
        return p
    raise SystemExit("--private-out はリポの外に置いてください（円の額を公開リポに書かないため）: %s" % p)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="月次レポートの頭に置く「全体の4段」を作る")
    ap.add_argument("--month", required=True, help="対象の月 YYYY-MM")
    ap.add_argument("--inputs", help="Zaim から出せない数を入れた非公開の JSON")
    ap.add_argument("--private-out", help="円の額入りの版を書く先（リポの外）")
    ap.add_argument("--csv-base", help="Zaim の年度 CSV の親フォルダ（既定は ZAIM_CSV_BASE_DIR か OneDrive）")
    args = ap.parse_args(argv)
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", args.month):
        raise SystemExit("--month は YYYY-MM で指定してください")

    private_path = safe_private_path(args.private_out) if args.private_out else None
    inputs = load_inputs(args.inputs)
    need = window(args.month, 15)  # 対象の3か月＋前の3か月の賞与を均す12か月
    years = {int(m[:4]) for m in need}
    rows, missing_years = load_csv_rows(years, Path(args.csv_base) if args.csv_base else None)
    if not rows:
        raise SystemExit("Zaim の CSV が読めません（年度: %s）" % "・".join(sorted(str(y) for y in years)))
    result = compute(aggregate_rows(rows), args.month, inputs)
    if missing_years:
        result["notes"].append("読めなかった年度の CSV: %s" % "・".join(missing_years))

    print(render_public(result))
    if private_path:
        private_path.parent.mkdir(parents=True, exist_ok=True)
        private_path.write_text(render_private(result), encoding="utf-8")
        os.chmod(private_path, 0o600)
        print("（円の額入りの版: %s）" % private_path, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

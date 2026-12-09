"""抜き出しの回を手本の表（ref_list）と突き合わせ、件数だけを出す。行ごとの差は非公開フォルダに保存する。

使い方:
  python scripts/kc_loan/kc_loan_compare.py --run-id <extract_run_id> [--save]
判定（手本の1行ごと）:
  合う       = 同じ金融機関の行があり、手本の表にある額・金利・期間・分類がすべて一致
  値が欠ける = 行はあるが、手本にある値のどれかが空（食い違いは無い）
  間違い     = 行はあるが、値か分類が食い違う
  抜け       = 対応する行が無い
  extra      = 手本の表に無い抜き出しの行（誤りとは限らない）
"""
from __future__ import annotations

import argparse
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kc_loan_lib as L  # noqa: E402

VALS = [("amount", "loan_amount_jpy_min", "loan_amount_jpy_max"), ("rate", "rate_pct_min", "rate_pct_max"),
        ("term", "term_months_min", "term_months_max")]


def lkey(r):
    k = L.nfkc(r.get("lender_key") or "")
    for s in ["株式会社", "(株)", " "]:
        k = k.replace(s, "")
    return k


def vals(r, name):
    _, a, b = next(v for v in VALS if v[0] == name)
    return {x for x in (r.get(a), r.get(b)) if x is not None}


def same(x: set, y: set) -> bool:
    if not x or not y:
        return False
    fx, fy = {round(float(v), 3) for v in x}, {round(float(v), 3) for v in y}
    return bool(fx & fy) and (max(fx) == max(fy) or min(fx) == min(fy))


def score(u, g, offset):
    if lkey(u) != lkey(g):
        return -1
    s = 3
    for name, *_ in VALS:
        if same(vals(u, name), vals(g, name)):
            s += 2
    if u.get("pref_code") and u.get("pref_code") == g.get("pref_code"):
        s += 2
    if u.get("loan_purpose") == g.get("loan_purpose"):
        s += 1
    if offset is not None and u.get("video_sec") is not None and g.get("video_sec") is not None:
        d = abs((g["video_sec"] - offset) - u["video_sec"])
        s += 2 if d <= 60 else (1 if d <= 180 else 0)
    return s


def judge(u, g):
    missing = wrong = False
    reasons = []
    for name, *_ in VALS:
        uv, gv = vals(u, name), vals(g, name)
        if uv and not gv:
            missing = True
            reasons.append(f"missing:{name}")
        elif uv and gv and not same(uv, gv):
            wrong = True
            reasons.append(f"wrong:{name}")
    if u.get("loan_purpose") != g.get("loan_purpose"):
        wrong = True
        reasons.append("wrong:purpose")
    return ("wrong" if wrong else "value_missing" if missing else "matched"), reasons


def compare(ref, ext):
    # 時刻のずれ（手本の時刻→動画全体の秒）を、額まで同じ組から推定する
    diffs = [g["video_sec"] - u["video_sec"] for u in ref for g in ext
             if lkey(u) == lkey(g) and same(vals(u, "amount"), vals(g, "amount")) and u.get("video_sec") and g.get("video_sec")]
    offset = statistics.median(diffs) if diffs else None
    pairs = sorted(((score(u, g, offset), i, j) for i, u in enumerate(ref) for j, g in enumerate(ext)), reverse=True)
    used_u, used_g, match = set(), set(), {}
    for s, i, j in pairs:
        if s < 3 or i in used_u or j in used_g:
            continue
        used_u.add(i); used_g.add(j); match[i] = j
    detail, counts, why = [], Counter(), Counter()
    for i, u in enumerate(ref):
        if i not in match:
            counts["missed"] += 1
            detail.append({"ref_item": u["item_no"], "result": "missed", "lender_type": u["lender_type"], "info_kind": u["info_kind"]})
            why["missed:" + u["info_kind"]] += 1
            continue
        res, reasons = judge(u, ext[match[i]])
        counts[res] += 1
        for r in reasons:
            why[r] += 1
        detail.append({"ref_item": u["item_no"], "ext_item": ext[match[i]]["item_no"], "result": res, "reasons": reasons})
    counts["extra"] = len(ext) - len(used_g)
    return counts, why, detail, offset


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--save", action="store_true", help="件数を kc_loan_compare_runs に記録する")
    a = ap.parse_args()
    sb = L.jarvis_client()
    run = sb.table("kc_prop_extract_runs").select("*").eq("run_id", a.run_id).single().execute().data
    cm = run["cycle_month"]
    ext = sb.table("kc_loan_items").select("*").eq("extract_run_id", a.run_id).is_("superseded_by", "null").execute().data
    ref = sb.table("kc_loan_items").select("*").eq("source_type", "ref_list").eq("cycle_month", cm).is_("superseded_by", "null").order("item_no").execute().data
    counts, why, detail, offset = compare(ref, ext)
    n = len(ref)
    pct = lambda k: f"{counts[k]}({counts[k] * 100 / n:.0f}%)" if n else "0"
    print(f"{cm} run={a.run_id} rules={run['prompt_version']} ref={n} ext={len(ext)} offset_sec={offset}")
    print(f"  合う={pct('matched')} 値が欠ける={pct('value_missing')} 間違い={pct('wrong')} 抜け={pct('missed')} 手本に無い行={counts['extra']}")
    print("  内訳:", dict(why.most_common()))
    L.write_private(L.PRIVATE_DIR / "compare" / f"{a.run_id}.json", {"counts": counts, "why": why, "detail": detail})
    if a.save:
        sb.rpc("kc_loan_add_compare", {"p": {"cycle_month": cm, "extract_run_id": a.run_id, "rules_version": run["prompt_version"],
                                             "ref_rows": n, "matched": counts["matched"], "value_missing": counts["value_missing"],
                                             "missed": counts["missed"], "wrong": counts["wrong"], "extra": counts["extra"],
                                             "note": "; ".join(f"{k}={v}" for k, v in why.most_common(8))}}).execute()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""613 Zaim鮮度・二重取込係 — 試運転（dry-run 専用・読むだけ）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_zaim_freshness_613.py trial            # 手元の書き出し・キャッシュを読む
  python3 scripts/jarvis_zaim_freshness_613.py trial --sample   # 架空の見本データで動かす
  python3 scripts/jarvis_zaim_freshness_613.py status           # 直近の試運転の要約

守ること（試運転）:
  読むだけ。Zaim にログインしない・CSV を取り込まない・送信しない・削除しない・お金に触れない・
  本番の表（Supabase・Zaim・changelog・zaim_dup_exclusions）へ書かない。--apply は存在しない。
  二重取込は「候補を数える」まで。消す・まとめる・集計から除く操作はしない。
  読む物（既存・読み取りだけ）: .jarvis_state の zaim_bank_sync.json／zaim_online_accounts.json／
  zaim_csv_weekly.json と、そこに書かれた CSV の写し。
記録: ~/.jarvis_state/613/（runs/<run_id>.json・daily_log.jsonl・latest.json）。口座名・店名・金額は書かない
  （件数・状態名・日付・伏せた短い印だけ）。
停止: JARVIS_ZAIM_FRESHNESS_613_DISABLE=1
正本: docs/AIエージェントチーム/600_リソース・家計室/613_Zaim鮮度・二重取込係/CLAUDE.md
工程番号は同フォルダ flow.json の n01〜n31 に合わせる（動かした所だけ executed。他は not_run）。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / ".jarvis_state" / "613"
# 既存の Zaim 書き出し・キャッシュ（読むだけ）。Mac の本体 checkout 側にある
SRC_STATE_CANDIDATES = [Path.home() / "git-repos" / ".jarvis_state", REPO / ".jarvis_state"]

# 鮮度の閾値
BANK_CACHE_MAX_H = 30  # 銀行連携チェックの結果がこれより古ければ「古い」
ONLINE_CACHE_MAX_H = 96  # Zaim 連携設定の読み取り（火・金の周期）
CSV_MAX_LAG_DAYS = 3  # CSV の最終取引日と今日の差

# 流れ図でまだ動かさない工程（器だけ・提案・人）。試運転では触れない
NOT_RUN = {
    "n05": "採用済みの重複基準の取得（Loopware owner_decisions）未実装のため触れない",
    "n08": "判断キュー表示（Loopware）未実装",
    "n09": "人の判断",
    "n10": "判断の記録（本番の表への書き込みなので試運転では行わない）",
    "n11": "反映依頼づくり（Zaim 反映に繋がるため行わない）",
    "n12": "手直しの検出（jarvis_zaim_learn に任せる。試運転では呼ばない）",
    "n13": "手直しの記録（本番の表）",
    "n14": "学習（本番の学習ルールを書き換えるため行わない）",
    "n15": "既存ルール一括採用（人）",
    "n16": "費目提案づくり",
    "n17": "人の承認",
    "n18": "過去分の見直し",
    "n19": "Zaim 画面で反映（試運転では行わない）",
    "n20": "保存の確認（反映をしないため対象なし）",
    "n21": "画面反映の確認（反映をしないため対象なし）",
    "n22": "changelog への保存（本番の表）",
    "n23": "Supabase への投影（本番の表）",
    "n24": "Slack #report 短報（送信しない）",
    "n25": "Slack #ops 通知（送信しない。本番では異常時のみ）",
    "n28": "人が見る",
    "n29": "戻す（人）",
    "n30": "次回開始時の基準取得（Loopware 未実装）",
    "n31": "昇格／降格の見守り（週次レビュー側）",
}


def now_jst(override: str | None = None) -> datetime:
    if override:
        return datetime.fromisoformat(override)
    return datetime.now(JST)


def short_id(*parts: Any) -> str:
    """伏せた短い印（元の値は戻せない）。"""
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
    return h[:8]


def parse_ts(s: Any) -> datetime | None:
    if not s or not isinstance(s, str):
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            t = datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=JST)
    return t


def load_json(path: Path) -> tuple[Any, str | None]:
    """(中身, エラー)。無い・壊れていれば中身 None。"""
    if not path.is_file():
        return None, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as e:
        return None, f"unreadable:{type(e).__name__}"


# ---------- 工程 n02 停止スイッチ ----------
def step_stop_switches(env: dict[str, str]) -> dict[str, Any]:
    names = sorted(k for k, v in env.items() if k.startswith("JARVIS_ZAIM_") and k.endswith("_DISABLE") and v in ("1", "true", "yes"))
    return {"step": "n02", "state": "executed", "disabled_switches": names, "ok": True}


# ---------- 工程 n03 取込結果（読むだけ。取り込まない） ----------
def step_csv_import_state(src: dict[str, Path], now: datetime) -> dict[str, Any]:
    d, err = load_json(src["csv_weekly"])
    if d is None:
        return {"step": "n03", "state": "executed", "verdict": "unverified", "reason": f"zaim_csv_weekly.json {err}"}
    last_ok = bool(d.get("last_ok"))
    ok_at = parse_ts(d.get("last_success_at"))
    age_h = round((now - ok_at).total_seconds() / 3600, 1) if ok_at else None
    return {
        "step": "n03", "state": "executed", "verdict": "ok" if last_ok else "last_run_failed",
        "last_ok": last_ok, "last_error_kind": d.get("last_error_kind") or None,
        "hours_since_last_success": age_h,
    }


# ---------- 工程 n04 CSV の検証 ----------
REQUIRED_COLS = ["日付", "カテゴリ", "支払元", "お店", "支出", "集計の設定"]


def read_csv_rows(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        rows = list(r)
        return rows, list(r.fieldnames or [])


def yen(r: dict[str, str]) -> int:
    try:
        return int(float((r.get("支出") or "0").replace(",", "") or 0))
    except ValueError:
        return 0


def step_csv_check(rows: list[dict[str, str]], cols: list[str], now: datetime, prev_rows: int | None) -> dict[str, Any]:
    missing = [c for c in REQUIRED_COLS if c not in cols]
    dates = sorted({(r.get("日付") or "")[:10] for r in rows if (r.get("日付") or "")[:10]})
    max_d = dates[-1] if dates else None
    lag = None
    if max_d:
        try:
            lag = (now.date() - datetime.strptime(max_d, "%Y-%m-%d").date()).days
        except ValueError:
            lag = None
    problems = []
    if missing:
        problems.append("列不足")
    if not rows:
        problems.append("行なし")
    if prev_rows and len(rows) < prev_rows * 0.9:
        problems.append("前回より行数が1割超減った")
    if lag is not None and lag > CSV_MAX_LAG_DAYS:
        problems.append(f"最終取引日が{lag}日前")
    verdict = "ng" if (missing or not rows or "前回より行数が1割超減った" in problems) else ("stale" if problems else "ok")
    return {"step": "n04", "state": "executed", "verdict": verdict, "rows": len(rows),
            "missing_columns": missing, "max_date": max_d, "lag_days": lag, "problems": problems}


# ---------- 重複の候補（n06）と分類（n07） ----------
def find_dup_candidates(rows: list[dict[str, str]]) -> dict[str, Any]:
    """候補を数えるだけ。除外・まとめはしない。

    型B: 同じ支払元・同日・同額・同店のちょうど2行で、片方だけ品目かメモがある。
    同日同額: 同じ支払元・同日・同額で2行以上（型Bに当たらないもの）。迷いとして数えるだけ。
    振替・残高調整の行・交通・すでに「集計に含めない」の行・支出0は対象外。
    """
    groups: dict[tuple[str, str, int, str], list[dict[str, str]]] = defaultdict(list)
    for r in rows:
        if (r.get("振替") or "").strip() not in ("", "0", "-") or (r.get("残高調整") or "").strip() not in ("", "0", "-"):
            continue
        amt = yen(r)
        if amt <= 0 or "交通" in (r.get("カテゴリ") or ""):  # 交通は対象外（K1・2026-11-24）
            continue
        if "含めない" in (r.get("集計の設定") or "") and "含める" not in (r.get("集計の設定") or ""):
            continue
        key = ((r.get("日付") or "")[:10], (r.get("支払元") or "").strip(), amt, (r.get("お店") or "").strip())
        groups[key].append(r)

    type_b, same_day = [], []
    by_day_amt: dict[tuple[str, str, int], list[tuple[str, dict[str, str]]]] = defaultdict(list)
    for key, g in groups.items():
        for r in g:
            by_day_amt[(key[0], key[1], key[2])].append((key[3], r))
        if len(g) == 2:
            described = [bool((r.get("品目") or "").strip() or (r.get("メモ") or "").strip()) for r in g]
            if described.count(True) == 1:
                type_b.append(key)
    b_keys = {(k[0], k[1], k[2]) for k in type_b}
    for k, items in by_day_amt.items():
        if len(items) >= 2 and k not in b_keys:
            same_day.append(k)
    return {
        "type_b": sorted(short_id(*k) for k in type_b),
        "same_day_same_amount": sorted(short_id(*k) for k in same_day),
    }


def step_dup_candidates(rows: list[dict[str, str]]) -> tuple[dict[str, Any], dict[str, Any]]:
    c = find_dup_candidates(rows)
    n06 = {"step": "n06", "state": "executed", "type_b": len(c["type_b"]),
           "same_day_same_amount": len(c["same_day_same_amount"]), "type_a": None,
           "type_a_note": "型A（レシート合計とカード1行）は jarvis_zaim_quality_check の判定で、試運転では再現しない（未確認）"}
    # 採用済み基準（n05）を読めないので、全候補を「迷い」に回す。自動で重複にしない
    total = n06["type_b"] + n06["same_day_same_amount"]
    n07 = {"step": "n07", "state": "executed", "default_dup": 0, "exception": 0, "undecided": total,
           "note": "採用済み基準（n05）が未実装のため全件を「迷い」に置く（自動で重複にしない）"}
    return n06, n07


# ---------- 鮮度（火金 09:00 の鮮度点検に当たる部分） ----------
def step_freshness(src: dict[str, Path], now: datetime) -> dict[str, Any]:
    bank, err_b = load_json(src["bank_sync"])
    online, err_o = load_json(src["online"])
    out: dict[str, Any] = {"step": "freshness", "state": "executed"}
    problems: list[str] = []

    if bank is None:
        out.update(bank_sync="unverified", bank_sync_reason=err_b)
        problems.append("銀行連携チェックの結果が読めない")
    else:
        t = parse_ts(bank.get("updated_at"))
        age_h = round((now - t).total_seconds() / 3600, 1) if t else None
        states = Counter()
        for k in ("ok", "alive_no_txn", "stale", "missing", "unlinkable"):
            states[k] = len(bank.get(k) or [])
        stale_items = bank.get("stale") or []
        sync_states = Counter((x.get("sync_state") or "none") for x in stale_items)
        out.update(
            bank_sync="old" if (age_h is None or age_h > BANK_CACHE_MAX_H) else "fresh",
            bank_sync_age_hours=age_h, bank_level=bank.get("level"), csv_max_date=bank.get("csv_max_date"),
            accounts=dict(states), stale_sync_states=dict(sync_states),
            stale_ids=sorted(short_id(x.get("id")) for x in stale_items),
        )
        if age_h is None or age_h > BANK_CACHE_MAX_H:
            problems.append("銀行連携チェックの結果が古い")
        if states["stale"] or states["missing"]:
            problems.append(f"遅れ{states['stale']}・未検出{states['missing']}")

    if online is None:
        out.update(online_accounts="unverified", online_reason=err_o)
        problems.append("Zaim 連携設定の読み取りが読めない")
    else:
        t = parse_ts(online.get("fetched_at"))
        age_h = round((now - t).total_seconds() / 3600, 1) if t else None
        accs = online.get("accounts") or []
        broken = sum(1 for a in accs if a.get("link_broken"))
        out.update(
            online_accounts="old" if (age_h is None or age_h > ONLINE_CACHE_MAX_H) else "fresh",
            online_age_hours=age_h, online_status=online.get("status"), online_count=len(accs),
            online_link_broken=broken,
        )
        if age_h is None or age_h > ONLINE_CACHE_MAX_H:
            problems.append("Zaim 連携設定の読み取りが古い")
        if broken:
            problems.append(f"連携切れ{broken}")
    out["problems"] = problems
    out["verdict"] = "unverified" if (bank is None or online is None) else ("stale" if problems else "fresh")
    return out


# ---------- 実行 ----------
SAMPLE_CSV = [
    ["日付", "方法", "カテゴリ", "カテゴリの内訳", "支払元", "入金先", "品目", "メモ", "お店", "通貨", "収入", "支出", "振替", "残高調整", "集計の設定"],
    ["2026-12-18", "payment", "食費", "食料品", "カードX", "-", "", "", "店A", "JPY", "0", "1200", "0", "0", "集計に含める"],
    ["2026-12-18", "payment", "食費", "食料品", "カードX", "-", "牛乳", "", "店A", "JPY", "0", "1200", "0", "0", "集計に含める"],
    ["2026-12-18", "payment", "日用品", "", "カードY", "-", "", "", "店B", "JPY", "0", "800", "0", "0", "集計に含める"],
    ["2026-12-18", "payment", "日用品", "", "カードY", "-", "", "", "店C", "JPY", "0", "800", "0", "0", "集計に含める"],
    ["2026-12-19", "payment", "交通", "", "カードX", "-", "", "", "店D", "JPY", "0", "300", "0", "0", "集計に含める"],
]


def write_sample(dirp: Path, now: datetime) -> dict[str, Path]:
    """架空の見本一式を dirp に作り、読み先のパスを返す。"""
    dirp.mkdir(parents=True, exist_ok=True)
    csvp = dirp / "sample.csv"
    with csvp.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(SAMPLE_CSV)
    iso = now.strftime("%Y-%m-%dT%H:%M:%S%z")
    (dirp / "bank_sync.json").write_text(json.dumps({
        "updated_at": iso, "level": "attention", "csv_max_date": "2026-12-19",
        "ok": [{"id": "s1"}], "alive_no_txn": [{"id": "s2"}], "missing": [], "unlinkable": [],
        "stale": [{"id": "s3", "sync_state": "sync_stopped"}],
    }), encoding="utf-8")
    (dirp / "online.json").write_text(json.dumps({
        "status": "ok", "fetched_at": iso, "accounts": [{"account": "架空口座1", "link_broken": False}, {"account": "架空口座2", "link_broken": True}],
    }), encoding="utf-8")
    (dirp / "csv_weekly.json").write_text(json.dumps({
        "last_ok": True, "last_success_at": iso, "csv_path": str(csvp),
    }), encoding="utf-8")
    return {"bank_sync": dirp / "bank_sync.json", "online": dirp / "online.json",
            "csv_weekly": dirp / "csv_weekly.json", "csv": csvp}


def default_sources() -> dict[str, Path]:
    base = next((p for p in SRC_STATE_CANDIDATES if (p / "zaim_bank_sync.json").is_file()), SRC_STATE_CANDIDATES[0])
    return {"bank_sync": base / "zaim_bank_sync.json", "online": base / "zaim_online_accounts.json",
            "csv_weekly": base / "zaim_csv_weekly.json", "csv": None}  # type: ignore[dict-item]


def run_trial(src: dict[str, Path], state_dir: Path, now: datetime, env: dict[str, str], *, sample: bool = False,
              csv_override: Path | None = None, trigger: str = "手動（試運転・dry-run）") -> dict[str, Any]:
    run_id = "613-" + now.strftime("%Y%m%d-%H%M%S")
    steps: list[dict[str, Any]] = []
    failures: list[str] = []
    steps.append({"step": "n01", "state": "executed", "trigger": trigger, "mode": "dry-run"})
    sw = step_stop_switches(env)
    steps.append(sw)

    if "JARVIS_ZAIM_FRESHNESS_613_DISABLE" in env and env["JARVIS_ZAIM_FRESHNESS_613_DISABLE"] in ("1", "true", "yes"):
        return {"run_id": run_id, "mode": "dry-run", "status": "skipped_disabled", "steps": steps}

    steps.append(step_csv_import_state(src, now))
    fresh = step_freshness(src, now)
    steps.append(fresh)

    # CSV の場所: 引数 > 見本 > csv_weekly.json の csv_path
    csv_path: Path | None = csv_override or (src.get("csv") if sample else None)
    if csv_path is None:
        cw, _ = load_json(src["csv_weekly"])
        if cw and cw.get("csv_path"):
            csv_path = Path(cw["csv_path"]).expanduser()
    rows: list[dict[str, str]] = []
    csv_read = {"rows": 0, "found": False}
    if csv_path is None or not csv_path.is_file():
        steps.append({"step": "n04", "state": "executed", "verdict": "unverified", "reason": "CSV の写しが見つからない"})
        steps.append({"step": "n06", "state": "skipped", "reason": "CSV 未確認のため候補を出せない"})
    else:
        try:
            rows, cols = read_csv_rows(csv_path)
            csv_read = {"rows": len(rows), "found": True}
        except (OSError, UnicodeDecodeError, csv.Error) as e:
            failures.append(f"CSV 読み取り失敗:{type(e).__name__}")
            steps.append({"step": "n04", "state": "executed", "verdict": "ng", "reason": f"読み取り失敗:{type(e).__name__}"})
            rows, cols = [], []
        else:
            prev, _ = load_json(state_dir / "latest.json")
            prev_rows = ((prev or {}).get("summary") or {}).get("csv_rows")
            steps.append(step_csv_check(rows, cols, now, prev_rows if isinstance(prev_rows, int) else None))
            if rows:
                n06, n07 = step_dup_candidates(rows)
                steps += [n06, n07]
    steps.append({"step": "n26", "state": "executed", "note": "この run の成否を別々に記録（本ファイル）"})
    steps.append({"step": "n27", "state": "executed", "note": "候補 0 は正常スキップ。成功に数えない"})
    for n, why in NOT_RUN.items():
        steps.append({"step": n, "state": "not_run", "reason": why})
    steps.sort(key=lambda s: (s["step"] != "freshness", s["step"]))

    n04 = next((s for s in steps if s["step"] == "n04"), {})
    n06 = next((s for s in steps if s["step"] == "n06"), {})
    n07 = next((s for s in steps if s["step"] == "n07"), {})
    n03 = next((s for s in steps if s["step"] == "n03"), {})
    summary = {
        "csv_rows": csv_read["rows"],
        "csv_found": csv_read["found"],
        "freshness": fresh.get("verdict"),
        "freshness_problems": fresh.get("problems", []),
        "csv_check": n04.get("verdict"),
        "csv_import_last_run": n03.get("verdict"),
        "dup_type_b": n06.get("type_b"),
        "dup_same_day_same_amount": n06.get("same_day_same_amount"),
        "dup_undecided": n07.get("undecided"),
        "failures": failures,
    }
    status = "failed" if failures else (
        "partial" if (summary["freshness"] != "fresh" or summary["csv_check"] not in ("ok",) or n03.get("verdict") != "ok") else "ok")
    return {"run_id": run_id, "mode": "dry-run", "sample": sample, "started_at": now.isoformat(), "status": status,
            "summary": summary, "steps": steps,
            "writes": "本番の表への書き込みなし（Zaim・Supabase・Slack・changelog・dup_exclusions は触らない）"}


def save_run(result: dict[str, Any], state_dir: Path) -> Path:
    (state_dir / "runs").mkdir(parents=True, exist_ok=True)
    p = state_dir / "runs" / f"{result['run_id']}.json"
    p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not result.get("sample"):
        (state_dir / "latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with (state_dir / "daily_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": result["run_id"], "status": result["status"], "sample": result.get("sample", False),
                            "summary": result.get("summary")}, ensure_ascii=False) + "\n")
    return p


def format_summary(r: dict[str, Any]) -> str:
    s = r.get("summary") or {}
    lines = [f"【613 Zaim鮮度・二重取込係（試運転 dry-run）】{r['status']}｜run {r['run_id']}"]
    if r["status"] == "skipped_disabled":
        return lines[0] + "｜停止スイッチで何もしなかった"
    lines += [
        f"・CSV {s.get('csv_rows')}行｜CSV検証 {s.get('csv_check')}｜直近の取込 {s.get('csv_import_last_run')}",
        f"・鮮度 {s.get('freshness')}（{'、'.join(s.get('freshness_problems') or []) or '指摘なし'}）",
        f"・二重取込の候補 型B {s.get('dup_type_b')}／同日同額 {s.get('dup_same_day_same_amount')}（全て未判断）",
        f"・失敗 {len(s.get('failures') or [])}件｜消す・まとめる操作は0",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="613 Zaim鮮度・二重取込（試運転・読むだけ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trial", help="試運転を1回（dry-run）")
    t.add_argument("--sample", action="store_true", help="架空の見本データで動かす")
    t.add_argument("--csv", type=Path, help="CSV の写しを指定")
    t.add_argument("--state-dir", type=Path, default=Path(os.environ.get("ZAIM613_STATE_DIR", DEFAULT_STATE)))
    t.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    t.add_argument("--json", action="store_true")
    t.add_argument("--trigger", default="手動（試運転・dry-run）", help="n01 に残す起点（定時の事前チェックは「定時（事前チェック）」）")
    s = sub.add_parser("status", help="直近の試運転の要約")
    s.add_argument("--state-dir", type=Path, default=Path(os.environ.get("ZAIM613_STATE_DIR", DEFAULT_STATE)))
    a = ap.parse_args(argv)

    if a.cmd == "status":
        d, err = load_json(a.state_dir / "latest.json")
        if d is None:
            print(f"試運転の記録なし（{err}）")
            return 1
        print(format_summary(d))
        return 0

    now = now_jst(a.now)
    state_dir: Path = a.state_dir
    state_dir.mkdir(parents=True, exist_ok=True)
    if a.sample:
        src = write_sample(state_dir / "sample_input", now)
    else:
        src = default_sources()
    result = run_trial(src, state_dir, now, dict(os.environ), sample=a.sample, csv_override=a.csv,
                       trigger=a.trigger)
    path = save_run(result, state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else format_summary(result))
    print(f"記録: {path}", file=sys.stderr)
    return 0 if result["status"] in ("ok", "partial", "skipped_disabled") else 1


if __name__ == "__main__":
    sys.exit(main())

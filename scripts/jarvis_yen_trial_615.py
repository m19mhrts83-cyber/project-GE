#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""615 円動向報告係 — 試運転（dry-run 専用）。

  cd ~/git-repos
  python3 scripts/jarvis_yen_trial_615.py trial            # 公開の相場を読んで検証・文面づくりまで
  python3 scripts/jarvis_yen_trial_615.py trial --sample   # 架空の値で動かす（ネットに出ない）
  python3 scripts/jarvis_yen_trial_615.py status           # 直近の試運転の要約

守ること（試運転）:
  読むだけ。送信しない（Slack に出さない）・削除しない・お金に触れない・本番の表（Supabase /yen・
  watch_status）・reports/・グラフ・.jarvis_state/yen_rate_watch.json へ書かない。--apply は存在しない。
  読む物: Yahoo USDJPY=X → 取れなければ Frankfurter（どちらも無料・キー不要の読み取りだけ）。
  既存の本線 scripts/jarvis_yen_rate_watch.py の取得・統計・比較・見立ての関数を再利用する（作り直さない）。
  Tavily（ニュース要約）は試運転では呼ばない。
  読めない・0件・古すぎる・値がおかしい時は「0件で成功」にせず failed にして止める（終了コード 1）。
記録: ~/.jarvis_state/615/（runs/<run_id>.json・daily_log.jsonl・latest.json）。公開の相場値と件数・状態だけ。
停止: JARVIS_YEN_RATE_WATCH_DISABLE=1（本線と共通）／JARVIS_YEN_TRIAL_615_DISABLE=1
正本: docs/AIエージェントチーム/600_リソース・家計室/615_円動向報告係/CLAUDE.md
工程番号は同フォルダ flow.json の n01〜n13 に合わせる（動かした所だけ executed。他は not_run）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / ".jarvis_state" / "615"

# 検証の目安（仮置き・flow.json の Q2・Q3 で人が決める）
MAX_LAG_DAYS = 5  # 最終日と今日の差。週末＋連休を見込んだ仮置き
MIN_ROWS = 30  # これ未満は「系列が足りない」
PX_MIN, PX_MAX = 50.0, 300.0  # USD/JPY として明らかにおかしい範囲

NOT_RUN = {
    "n02": "人の依頼（会話）。試運転は手動起動のみ",
    "n07": "グラフ PNG の書き出し（reports/ へ書くため行わない）",
    "n08": "reports/ への控え（書き込みなし）",
    "n09": "Slack #report には元々出さない（異常の時だけ・2026-12-11）。#ops も試運転では送信しない",
    "n10": "Supabase yen_rate_daily への投影（本番の表）",
    "n12": "人が見る",
    "n13": "売買・発注は作らない（やらない工程）",
}


def now_jst(override: str | None = None) -> datetime:
    return datetime.fromisoformat(override) if override else datetime.now(JST)


def load_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as e:
        return None, f"unreadable:{type(e).__name__}"


def sample_rows(now: datetime, days: int = 500, base: float = 150.0) -> list[dict[str, Any]]:
    """架空の系列（ネットに出ない確認用）。平日だけ・ゆるい波。"""
    rows: list[dict[str, Any]] = []
    d = now.date() - timedelta(days=days)
    i = 0
    while d <= now.date():
        if d.weekday() < 5:
            px = round(base + (i % 40) * 0.1 - 2.0, 3)
            rows.append({"symbol": "USDJPY", "trade_date": d.isoformat(), "close": px,
                         "high": round(px + 0.4, 3), "low": round(px - 0.4, 3), "source": "sample"})
            i += 1
        d += timedelta(days=1)
    return rows


# ---------- n03 停止スイッチ ----------
def step_stop_switch(env: dict[str, str], state_disabled: bool) -> dict[str, Any]:
    names = sorted(k for k in ("JARVIS_YEN_RATE_WATCH_DISABLE", "JARVIS_YEN_TRIAL_615_DISABLE")
                   if env.get(k, "").strip() in ("1", "true", "yes"))
    if state_disabled:
        names.append("state:disabled")
    return {"step": "n03", "state": "executed", "disabled_switches": names, "ok": not names}


# ---------- n05 取得結果の検証 ----------
def step_validate(rows: list[dict[str, Any]], source: str, now: datetime,
                  prev_rows: int | None = None) -> dict[str, Any]:
    """0件・古い・欠損・値のおかしさを failed にする（0件を成功にしない）。"""
    problems: list[str] = []
    if not rows:
        return {"step": "n05", "state": "executed", "verdict": "failed", "problems": ["系列が0件"]}
    if len(rows) < MIN_ROWS:
        problems.append(f"系列が短い（{len(rows)}件 < {MIN_ROWS}）")
    dates: list[date] = []
    bad_px = 0
    for r in rows:
        try:
            dates.append(date.fromisoformat(str(r["trade_date"])))
            px = float(r["close"])
        except (KeyError, TypeError, ValueError):
            bad_px += 1
            continue
        if not (PX_MIN <= px <= PX_MAX):
            bad_px += 1
    if bad_px:
        problems.append(f"読めない・範囲外の値 {bad_px}件")
    lag: int | None = None
    if dates:
        if dates != sorted(dates):
            problems.append("日付が昇順でない")
        if len(set(dates)) != len(dates):
            problems.append("日付が重複している")
        lag = (now.date() - max(dates)).days
        if lag > MAX_LAG_DAYS:
            problems.append(f"最終日が古い（{lag}日前 > {MAX_LAG_DAYS}日）")
        if lag < 0:
            problems.append("最終日が未来")
    if prev_rows and len(rows) < prev_rows * 0.9:
        problems.append(f"前回より件数が1割超減った（{prev_rows}→{len(rows)}）")
    if problems:
        verdict = "failed"
    elif source != "yahoo" and source != "sample":
        verdict = "partial"  # 予備（Frankfurter）で取れた。高安は終値と同じになる
        problems.append("予備の取得元で取れた（高安は終値と同じ）")
    else:
        verdict = "ok"
    return {"step": "n05", "state": "executed", "verdict": verdict, "problems": problems,
            "rows": len(rows), "lag_days": lag}


# ---------- n06 統計・比較・見立て ----------
def step_compute(rows: list[dict[str, Any]], yen_mod: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    st_all = yen_mod.stats(rows)
    compares = yen_mod.compare_windows(rows)
    evaluation = yen_mod.build_evaluation(st_all=st_all, compares=compares, news="")
    short_view = yen_mod.build_short_view(st_all=st_all, compares=compares)
    missing = [c["label"] for c in compares if c.get("missing")]
    banned = [w for w in ("買い", "売り", "ロング", "ショート", "エントリー") if w in evaluation + short_view]
    verdict = "ok"
    problems: list[str] = []
    if not st_all or not compares:
        verdict, problems = "failed", ["統計・比較が作れない"]
    elif missing:
        verdict, problems = "partial", [f"比較できない期間: {'、'.join(missing)}"]
    if banned:
        verdict = "failed"
        problems.append(f"売買を思わせる語が文面に出た: {'、'.join(banned)}")
    step = {"step": "n06", "state": "executed", "verdict": verdict, "problems": problems,
            "last": st_all.get("last"), "last_date": st_all.get("last_date"),
            "change_pct": st_all.get("change_pct"),
            "compares": [{"label": c["label"], "change_pct": c.get("change_pct"), "missing": c.get("missing")}
                         for c in compares],
            "short_view": short_view, "news": "not_run(Tavily は試運転で呼ばない)"}
    return step, st_all


def run_trial(state_dir: Path, now: datetime, env: dict[str, str], *, sample: bool = False,
              fetch: Callable[[], tuple[list[dict[str, Any]], str]] | None = None,
              yen_mod: Any = None, trigger: str = "手動（試運転・dry-run）") -> dict[str, Any]:
    if yen_mod is None:
        import jarvis_yen_rate_watch as yen_mod  # 既存の本線の関数を使う（作り直さない）
    run_id = now.strftime("%Y%m%dT%H%M%S") + ("-sample" if sample else "")
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "trigger": trigger}]
    base = {"run_id": run_id, "mode": "dry-run", "sample": sample, "started_at": now.isoformat(),
            "writes": "本番の表・reports・グラフ・Slack には何も書かない／送らない"}

    # n03 停止スイッチ（本線のスイッチと共通）
    state_disabled = bool((load_json(yen_mod.STATE_PATH)[0] or {}).get("disabled")) if not sample else False
    sw = step_stop_switch(env, state_disabled)
    steps.append(sw)
    if not sw["ok"]:
        return {**base, "status": "skipped_disabled", "summary": {"failures": []}, "steps": steps}

    failures: list[str] = []
    rows: list[dict[str, Any]] = []
    source = "none"
    # n04 取得（読むだけ。失敗は失敗として止める）
    try:
        rows, source = (fetch or yen_mod.fetch_series)() if not sample else (sample_rows(now), "sample")
        steps.append({"step": "n04", "state": "executed", "source": source, "rows": len(rows)})
    except Exception as e:  # noqa: BLE001 — 取得失敗は種類だけ記録
        failures.append(f"取得失敗:{type(e).__name__}")
        steps.append({"step": "n04", "state": "executed", "source": "none", "rows": 0,
                      "error": type(e).__name__})

    prev, _ = load_json(state_dir / "latest.json")
    prev_rows = ((prev or {}).get("summary") or {}).get("rows") if not sample else None
    n05 = step_validate(rows, source, now, prev_rows if isinstance(prev_rows, int) else None) if not failures else {
        "step": "n05", "state": "skipped", "verdict": "failed", "reason": "取得失敗のため検証できない（成功にしない）"}
    steps.append(n05)
    if n05["verdict"] == "failed":
        failures += [f"検証:{p}" for p in n05.get("problems", [])] or (["検証できない"] if failures else [])

    n06: dict[str, Any] = {"step": "n06", "state": "skipped", "reason": "検証が通らないため計算しない"}
    if n05["verdict"] in ("ok", "partial"):
        n06, _ = step_compute(rows, yen_mod)
        if n06["verdict"] == "failed":
            failures += [f"計算:{p}" for p in n06["problems"]]
    steps.append(n06)

    for n, why in NOT_RUN.items():
        steps.append({"step": n, "state": "not_run", "reason": why})
    # n11: 本番なら失敗時だけ #ops。試運転は送らず「出すはずだった」と記録
    steps.append({"step": "n11", "state": "not_run", "would_notify_ops": bool(failures),
                  "reason": "Slack #ops は送信しない（本番では取得失敗の時だけ）"})
    steps.sort(key=lambda s: s["step"])

    verdicts = [n05.get("verdict"), n06.get("verdict")]
    status = "failed" if failures else ("partial" if "partial" in verdicts else "ok")
    summary = {"source": source, "rows": len(rows), "last_date": n06.get("last_date"), "last": n06.get("last"),
               "validate": n05.get("verdict"), "compute": n06.get("verdict"), "failures": failures,
               "would_notify_ops": bool(failures)}
    return {**base, "status": status, "summary": summary, "steps": steps}


def save_run(result: dict[str, Any], state_dir: Path) -> Path:
    (state_dir / "runs").mkdir(parents=True, exist_ok=True)
    p = state_dir / "runs" / f"{result['run_id']}.json"
    p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not result.get("sample") and result["status"] != "skipped_disabled":
        (state_dir / "latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with (state_dir / "daily_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": result["run_id"], "status": result["status"],
                            "sample": result.get("sample", False), "summary": result.get("summary")},
                           ensure_ascii=False) + "\n")
    return p


def format_summary(r: dict[str, Any]) -> str:
    s = r.get("summary") or {}
    head = f"【615 円動向報告係（試運転 dry-run）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    lines = [head,
             f"・取得 {s.get('source')} {s.get('rows')}件｜最終日 {s.get('last_date')}｜終値 {s.get('last')}",
             f"・検証 {s.get('validate')}｜計算 {s.get('compute')}",
             f"・失敗 {len(s.get('failures') or [])}件｜送信0・書き込み0"]
    for f in s.get("failures") or []:
        lines.append(f"  - {f}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="615 円動向報告（試運転・読むだけ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trial", help="試運転を1回（dry-run）")
    t.add_argument("--sample", action="store_true", help="架空の値で動かす（ネットに出ない）")
    t.add_argument("--state-dir", type=Path, default=Path(os.environ.get("YEN615_STATE_DIR", DEFAULT_STATE)))
    t.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    t.add_argument("--json", action="store_true")
    s = sub.add_parser("status", help="直近の試運転の要約")
    s.add_argument("--state-dir", type=Path, default=Path(os.environ.get("YEN615_STATE_DIR", DEFAULT_STATE)))
    a = ap.parse_args(argv)

    if a.cmd == "status":
        d, err = load_json(a.state_dir / "latest.json")
        if d is None:
            print(f"試運転の記録なし（{err}）")
            return 1
        print(format_summary(d))
        return 0

    now = now_jst(a.now)
    a.state_dir.mkdir(parents=True, exist_ok=True)
    result = run_trial(a.state_dir, now, dict(os.environ), sample=a.sample)
    path = save_run(result, a.state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else format_summary(result))
    print(f"記録: {path}", file=sys.stderr)
    return 0 if result["status"] in ("ok", "partial", "skipped_disabled") else 1


if __name__ == "__main__":
    sys.exit(main())

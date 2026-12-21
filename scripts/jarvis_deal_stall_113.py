#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""113 物件買進め確認係 — 試運転（dry-run 専用・読むだけ）: 停滞案件の見回り。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_deal_stall_113.py trial            # KURASHIFT の案件を読むだけ
  python3 scripts/jarvis_deal_stall_113.py trial --sample   # 架空の見本で動かす
  python3 scripts/jarvis_deal_stall_113.py status           # 直近の要約

守ること（試運転）:
  読むだけ。Slack に投稿しない・Notion に書かない・Supabase に書かない・削除しない・送信しない・
  お金に触れない・KURASHIFT の status を変えない。--apply は存在しない。
  案件の抽出と「動いた日」の計算は既存の kurashift_deal_active_113.py の関数をそのまま使う
  （同じ基準＝14日動きなし・次回確認日の超過）。AI は呼ばない（実行時 AI なし）。
記録: ~/git-repos/.jarvis_state/113/（runs/<run_id>.json・daily_log.jsonl・latest.json）。
  物件名・地名・金額は書かない（件数・段階名・日数・伏せた短い印だけ）。見本は latest.json を上書きしない。
停止: JARVIS_DEAL_STALL_113_DISABLE=1
正本: docs/AIエージェントチーム/100_連絡・物件動向把握室/113_物件買進め確認係/CLAUDE.md
工程番号は同フォルダ flow.json の n01〜n08 に合わせる（動かした所だけ executed。他は not_run）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kurashift_deal_active_113 as base  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JST = dt.timezone(dt.timedelta(hours=9))
DEFAULT_STATE = Path.home() / "git-repos" / ".jarvis_state" / "113"

STALL_DAYS = base.CHECK_INTERVAL_DAYS  # 14日動きなし
MID_DAYS = 21
HIGH_DAYS = 30
PRIORITY_LABEL = {"high": "高", "mid": "中", "low": "低"}

# 試運転では動かさない工程（人・本番の保存・送信）
NOT_RUN = {
    "n06": "人が一覧と要約を確かめる（人の判断。試運転では求めない）",
    "n07": "見回り履歴の本番保存（Notion／管理 DB）。試運転はこのフォルダのログだけ",
}

SAMPLE_DEALS: list[dict[str, Any]] = [
    # 架空。物件名・地名・金額は実在と無関係
    {"id": "sample-a", "status": "offer", "updated_at": "2026-11-01T09:00:00+09:00",
     "summary_json": {"acquisition": {"stage": "offer_submitted"}}, "_events": [], "_comms": []},
    {"id": "sample-b", "status": "loan", "updated_at": "2026-12-15T09:00:00+09:00",
     "summary_json": {"acquisition": {"stage": "loan_applied"}}, "_events": [], "_comms": []},
    {"id": "sample-c", "status": "viewing", "updated_at": "2026-12-01T09:00:00+09:00",
     "summary_json": {"viewing": {"step": "scheduled", "date": "2026-12-10"}}, "_events": [], "_comms": []},
    {"id": "sample-d", "status": "info", "updated_at": "2026-10-20T09:00:00+09:00",
     "summary_json": {"pursue": True, "slack_deal_active": {"ts": "1.1", "state": "active",
                                                            "next_check_at": "2026-12-01", "last_moved_at": "2026-10-20"}},
     "_events": [], "_comms": []},
    {"id": "sample-e", "status": "viewing", "updated_at": "2026-12-20T09:00:00+09:00",
     "summary_json": {"viewing": {"step": "candidate"}}, "_events": [], "_comms": []},  # 自動昇格→対象外
    {"id": "sample-f", "status": "passed", "updated_at": "2026-09-01T09:00:00+09:00",
     "summary_json": {}, "_events": [], "_comms": []},  # 見送り→対象外
]


def short_id(*parts: Any) -> str:
    """伏せた短い印（元の値は戻せない）。"""
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:8]


def priority_for(idle: int | None, due: bool, viewing_overdue: bool) -> str:
    """停滞の優先度（高・中・低）。ルールだけ。"""
    if idle is not None and idle >= HIGH_DAYS:
        return "high"
    if (idle is not None and idle >= MID_DAYS) or viewing_overdue:
        return "mid"
    return "low"


def viewing_overdue(deal: dict[str, Any], today: dt.date) -> bool:
    """内見日が過ぎたのに「内見済」に進んでいない。"""
    vd = base.viewing_date(deal)
    if not vd or str(deal.get("status")) != "viewing":
        return False
    v = base.sj_of(deal).get("viewing") or {}
    try:
        return dt.date.fromisoformat(vd) < today and v.get("step") != "done"
    except ValueError:
        return False


def analyze(deals: list[dict[str, Any]], today: dt.date) -> dict[str, Any]:
    """n03 構造化 → n04 停滞抽出 → n05 要約。純関数。deals の各行は _events／_comms を持つ。"""
    targets = [d for d in deals if base.is_target(d)]
    skipped = len(deals) - len(targets)
    rows: list[dict[str, Any]] = []
    for d in targets:
        moved = base.last_moved_at(d, d.get("_events") or [], d.get("_comms") or [])
        idle = (today - moved.astimezone(base.JST).date()).days if moved else None
        due = base.is_due(d, today)
        vo = viewing_overdue(d, today)
        stalled = (idle is not None and idle >= STALL_DAYS) or due or vo
        rows.append({
            "ref": short_id(d.get("id")),
            "stage": base.stage_label(d),
            "idle_days": idle,
            "no_date": idle is None,
            "due": due,
            "viewing_overdue": vo,
            "stalled": stalled,
            "priority": priority_for(idle, due, vo) if stalled else None,
            "next_step": base.next_step(d),
        })
    stalled = [r for r in rows if r["stalled"]]
    by_priority = Counter(r["priority"] for r in stalled)
    by_stage = Counter(r["stage"] for r in stalled)
    no_date = sum(1 for r in rows if r["no_date"])
    return {
        "targets": len(targets),
        "not_target": skipped,
        "stalled": len(stalled),
        "by_priority": {k: by_priority.get(k, 0) for k in ("high", "mid", "low")},
        "by_stage": dict(by_stage),
        "due": sum(1 for r in stalled if r["due"]),
        "viewing_overdue": sum(1 for r in stalled if r["viewing_overdue"]),
        "no_date": no_date,
        "items": sorted(stalled, key=lambda r: (-(r["idle_days"] or 0), r["ref"])),
    }


def fetch_live(today: dt.date) -> tuple[list[dict[str, Any]], str | None, int]:
    """n02: KURASHIFT（Supabase）を読むだけ。(案件, 失敗理由, 読み取り失敗の件数)。"""
    try:
        sb = base.sb_client()
    except SystemExit as e:
        return [], f"接続情報なし:{e}", 0
    except Exception as e:  # supabase 未導入など
        return [], f"接続失敗:{type(e).__name__}", 0
    try:
        rows = base.fetch_candidates(sb)
    except Exception as e:
        return [], f"案件の読み取り失敗:{type(e).__name__}", 0
    targets = [d for d in rows if base.is_target(d)]
    out = []
    for d in rows:
        d = dict(d)
        if base.is_target(d):
            d["_events"] = base.fetch_event_times(sb, str(d["id"]))
            d["_comms"] = base.fetch_comm_times(sb, str(d["id"]))
        out.append(d)
    return out, None, len(targets)


def run_trial(*, sample: bool, state_dir: Path, today: dt.date, env: dict[str, str] | None = None,
              deals_override: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    env = os.environ if env is None else env
    now = dt.datetime.now(JST)
    run_id = now.strftime("%Y%m%d_%H%M%S") + ("_sample" if sample else "")
    base_res = {"run_id": run_id, "mode": "dry-run", "sample": sample, "started_at": now.isoformat(),
                "writes": "本番の表・Slack・Notion への書き込みなし（読むだけ）"}
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "note": "手動起動（試運転・定時なし）"}]
    if env.get("JARVIS_DEAL_STALL_113_DISABLE") in ("1", "true", "yes"):
        steps[0]["note"] = "停止スイッチあり。何もしない"
        return {**base_res, "status": "skipped_disabled", "summary": {}, "steps": steps}

    failures: list[str] = []
    if sample:
        deals, err = SAMPLE_DEALS, None
        steps.append({"step": "n02", "state": "executed", "source": "sample", "rows": len(deals)})
    elif deals_override is not None:
        deals, err = deals_override, None
        steps.append({"step": "n02", "state": "executed", "source": "override", "rows": len(deals)})
    else:
        deals, err, _ = fetch_live(today)
        if err:
            failures.append(err)
            steps.append({"step": "n02", "state": "executed", "source": "supabase", "verdict": "ng", "reason": err})
        else:
            steps.append({"step": "n02", "state": "executed", "source": "supabase", "rows": len(deals)})

    result: dict[str, Any] | None = None
    if err:
        # 読めなかったものを「停滞 0 件」と扱わない（成功に数えない）
        for n in ("n03", "n04", "n05"):
            steps.append({"step": n, "state": "skipped", "reason": "n02 が読めなかったため判定しない"})
    else:
        result = analyze(deals, today)
        steps.append({"step": "n03", "state": "executed", "targets": result["targets"],
                      "not_target": result["not_target"], "no_date": result["no_date"]})
        steps.append({"step": "n04", "state": "executed", "stalled": result["stalled"],
                      "by_priority": result["by_priority"], "due": result["due"],
                      "viewing_overdue": result["viewing_overdue"]})
        steps.append({"step": "n05", "state": "executed", "note": "ルールで要約（AI なし）。案件の中身は出さず件数と印だけ"})
    for n, why in NOT_RUN.items():
        steps.append({"step": n, "state": "not_run", "reason": why})
    steps.append({"step": "n08", "state": "executed", "note": "報告は作るだけで送らない（要約の1行目＝報告の型）"})

    if failures:
        status = "failed"
    elif result and result["no_date"]:
        status = "partial"
    else:
        status = "ok"
    summary = {"targets": None, "stalled": None, "by_priority": None, "failures": failures}
    items: list[dict[str, Any]] = []
    if result:
        summary.update({k: result[k] for k in ("targets", "not_target", "stalled", "by_priority", "by_stage",
                                               "due", "viewing_overdue", "no_date")})
        items = [{k: v for k, v in r.items() if k != "next_step"} for r in result["items"]]
    return {**base_res, "status": status, "summary": summary, "stalled_items": items, "steps": steps}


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
    head = f"【113 物件買進め確認係（試運転 dry-run）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    if s.get("stalled") is None:
        return head + "\n・案件を読めなかったため判定していない（停滞 0 件ではない）\n・失敗: " + "、".join(s.get("failures") or [])
    bp = s["by_priority"]
    return "\n".join([
        head,
        f"・対象 {s['targets']}件（対象外 {s['not_target']}件）｜停滞 {s['stalled']}件（高 {bp['high']}／中 {bp['mid']}／低 {bp['low']}）",
        f"・内訳: 次回確認日超過 {s['due']}／内見日超過 {s['viewing_overdue']}／動いた日が出せない {s['no_date']}",
        f"・失敗 {len(s['failures'])}件｜送信・投稿・書き込み・削除は0",
    ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trial", help="試運転を1回（読むだけ）")
    t.add_argument("--sample", action="store_true", help="架空の見本で動かす")
    t.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    t.add_argument("--today", help="基準日 YYYY-MM-DD（試し用）")
    s = sub.add_parser("status", help="直近の試運転の要約")
    s.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    a = ap.parse_args(argv)
    if a.cmd == "status":
        p = a.state_dir / "latest.json"
        if not p.is_file():
            print("まだ試運転の記録がありません")
            return 1
        print(format_summary(json.loads(p.read_text(encoding="utf-8"))))
        return 0
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(JST).date()
    result = run_trial(sample=a.sample, state_dir=a.state_dir, today=today)
    if result["status"] != "skipped_disabled":
        save_run(result, a.state_dir)
    print(format_summary(result))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())

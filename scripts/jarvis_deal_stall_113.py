#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""113 物件買進め確認係 — 停滞案件の見回り（本番: 月曜カードの頭の1行＋見回りの記録）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_deal_stall_113.py run              # 本番: KURASHIFT を読み、記録を Supabase に1行書く（Slack なし）
  python3 scripts/jarvis_deal_stall_113.py trial            # 試運転: 読むだけ（Supabase にも書かない）
  python3 scripts/jarvis_deal_stall_113.py trial --sample   # 架空の見本で動かす
  python3 scripts/jarvis_deal_stall_113.py status           # 直近の要約（手元のログ）

本番の形（2026-12-21 松野さん #ai-hub・Q1=B／Q2=Supabase＋ダッシュボード／Q3=A）:
  ・優先度: 14日動きなし＝中、21日以上＝高。内見日を過ぎた物は中（21日以上なら高）。次回確認日の超過だけ＝低
  ・定時は新しく作らない。既存の GHA deal-active-113.yml（毎朝 07:30）が月曜に「どうしますか？」カードを出す時、
    kurashift_deal_active_113.py が monday_head() を呼び、カードの頭に1行の要約を付ける
  ・見回り1回ごとに Supabase public.deal_stall_113_runs へ1行（件数・段階・日数・案件 id だけ。物件名・取引先・金額は入れない）。
    画面は Jarvis ダッシュボード /deal-stall-113
  ・失敗（読めない・記録が書けない）は終了コード 1 → GHA の失敗の段が #ops に知らせる。読めなかった時を停滞0件と扱わない
守ること: KURASHIFT の status を変えない・送信しない・削除しない・お金に触れない。AI は呼ばない（実行時 AI なし）。
  案件の抽出と「動いた日」は既存の kurashift_deal_active_113.py の関数をそのまま使う。
手元の記録: ~/git-repos/.jarvis_state/113/（runs/<run_id>.json・daily_log.jsonl・latest.json）。見本は latest.json を上書きしない。
停止: JARVIS_DEAL_STALL_113_DISABLE=1
正本: docs/AIエージェントチーム/100_連絡・物件動向把握室/113_物件買進め確認係/CLAUDE.md
工程番号は同フォルダ flow.json の n01〜n08 に合わせる。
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

STALL_DAYS = base.CHECK_INTERVAL_DAYS  # 14日動きなし＝停滞
MID_DAYS = 14   # 2026-12-21 松野さん Q1=B（14日＝中）
HIGH_DAYS = 21  # 2026-12-21 松野さん Q1=B（21日＝高）
RUNS_TABLE = "deal_stall_113_runs"
DASHBOARD_URL = "https://jarvis-dashboard-amber.vercel.app/deal-stall-113"
RULES = {"stall_days": STALL_DAYS, "mid_days": MID_DAYS, "high_days": HIGH_DAYS,
         "viewing_overdue": "mid", "decided": "2026-12-21 松野さん Q1=B"}
PRIORITY_LABEL = {"high": "高", "mid": "中", "low": "低"}

# 試運転では動かさない工程（人・本番の保存・送信）
NOT_RUN = {
    "n06": "人が一覧と要約を確かめる（人の判断。試運転では求めない）",
    "n07": "見回りの記録（Supabase deal_stall_113_runs）。試運転は手元のログだけ",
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
    return "low"  # 次回確認日の超過だけ（14日未満）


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
            "deal_id": str(d.get("id")),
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


def connect() -> tuple[Any, str | None]:
    try:
        return base.sb_client(), None
    except SystemExit as e:
        return None, f"接続情報なし:{e}"
    except Exception as e:  # supabase 未導入など
        return None, f"接続失敗:{type(e).__name__}"


def fetch_live(today: dt.date, sb: Any = None) -> tuple[list[dict[str, Any]], str | None, int]:
    """n02: KURASHIFT（Supabase）を読むだけ。(案件, 失敗理由, 読み取り失敗の件数)。"""
    if sb is None:
        sb, err = connect()
        if err:
            return [], err, 0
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
              deals_override: list[dict[str, Any]] | None = None, record: bool = False,
              trigger: str = "manual", sb: Any = None) -> dict[str, Any]:
    """1回の見回り。record=True なら n07 で Supabase に1行書く（sample では書かない）。"""
    env = os.environ if env is None else env
    record = record and not sample
    now = dt.datetime.now(JST)
    run_id = now.strftime("%Y%m%d_%H%M%S") + ("_sample" if sample else "") + ("" if record else "_dry")
    base_res = {"run_id": run_id, "mode": "record" if record else "dry-run", "sample": sample,
                "trigger": trigger, "started_at": now.isoformat(), "rules": RULES,
                "writes": "Supabase deal_stall_113_runs に1行（件数・段階・日数・案件 id だけ）" if record
                else "本番の表・Slack への書き込みなし（読むだけ）"}
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed",
                                    "note": "月曜カードの回（GHA deal-active-113）" if trigger == "monday_card" else "手動起動"}]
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
        deals, err, _ = fetch_live(today, sb=sb)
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
    steps.append({"step": "n06", "state": "not_run", "reason": NOT_RUN["n06"]})
    summary = {"targets": None, "stalled": None, "by_priority": None, "failures": failures}
    items: list[dict[str, Any]] = []
    if result:
        summary.update({k: result[k] for k in ("targets", "not_target", "stalled", "by_priority", "by_stage",
                                               "due", "viewing_overdue", "no_date")})
        items = [{k: v for k, v in r.items() if k != "next_step"} for r in result["items"]]
    status = "failed" if failures else ("partial" if result and result["no_date"] else "ok")
    out = {**base_res, "status": status, "summary": summary, "stalled_items": items, "steps": steps}
    out["head_line"] = head_line(out)
    if record:
        if sb is None:
            sb, cerr = connect()
            if cerr:
                failures.append(cerr)
        werr = write_record(sb, out, today) if sb is not None else "接続なし"
        if werr:
            failures.append(f"記録が書けない:{werr}")
            steps.append({"step": "n07", "state": "executed", "verdict": "ng", "reason": werr})
        else:
            steps.append({"step": "n07", "state": "executed", "table": RUNS_TABLE})
    else:
        steps.append({"step": "n07", "state": "not_run", "reason": NOT_RUN["n07"]})
    steps.append({"step": "n08", "state": "executed",
                  "note": "月曜カードの頭の1行（カードは kurashift_deal_active_113.py が出す）" if trigger == "monday_card"
                  else "画面に出すだけ（Slack に送らない）"})
    out["status"] = "failed" if failures else out["status"]
    return out


def record_row(r: dict[str, Any], today: dt.date) -> dict[str, Any]:
    """deal_stall_113_runs の1行。物件名・取引先・金額は入れない（案件 id・段階・日数・件数だけ）。"""
    s = r.get("summary") or {}
    bp = s.get("by_priority") or {}
    items = [{k: it.get(k) for k in ("deal_id", "ref", "stage", "idle_days", "priority", "due", "viewing_overdue", "no_date")}
             for it in (r.get("stalled_items") or [])][:200]
    return {
        "run_id": r["run_id"],
        "ran_at": r["started_at"],
        "day": today.isoformat(),
        "trigger": r.get("trigger") or "manual",
        "status": r["status"] if r["status"] in ("ok", "partial", "failed") else "failed",
        "targets": s.get("targets"),
        "not_target": s.get("not_target"),
        "stalled": s.get("stalled"),
        "high": bp.get("high"),
        "mid": bp.get("mid"),
        "low": bp.get("low"),
        "due": s.get("due"),
        "viewing_overdue": s.get("viewing_overdue"),
        "no_date": s.get("no_date"),
        "by_stage": s.get("by_stage") or {},
        "items": items,
        "failures": [str(f)[:200] for f in (s.get("failures") or [])][:10],
        "head_line": (r.get("head_line") or "")[:300] or None,
        "rules": r.get("rules") or RULES,
    }


def write_record(sb: Any, r: dict[str, Any], today: dt.date) -> str | None:
    """n07: 1行 upsert（run_id で重複しない）。失敗の理由（短い）を返す。成功は None。"""
    try:
        sb.table(RUNS_TABLE).upsert(record_row(r, today), on_conflict="run_id").execute()
    except Exception as e:  # noqa: BLE001
        return type(e).__name__ + ":" + str(e)[:120]
    return None


def head_line(r: dict[str, Any]) -> str:
    """月曜カードの頭の1行（n08）。物件名は出さない。"""
    s = r.get("summary") or {}
    if r.get("status") == "skipped_disabled":
        return "見回り: 停止中"
    if s.get("stalled") is None:
        return "見回り: 案件を読めず判定していません（停滞0件ではない・#ops）"
    bp = s["by_priority"]
    bits = [f"停滞 {s['stalled']}件（高 {bp['high']}／中 {bp['mid']}／低 {bp['low']}）"]
    if s.get("viewing_overdue"):
        bits.append(f"内見日超過 {s['viewing_overdue']}")
    if s.get("no_date"):
        bits.append(f"動いた日なし {s['no_date']}")
    return "見回り: " + "・".join(bits) + f"｜<{DASHBOARD_URL}|一覧>"


def monday_head(sb: Any, today: dt.date, *, apply: bool, state_dir: Path = DEFAULT_STATE,
                env: dict[str, str] | None = None) -> tuple[str | None, bool]:
    """月曜カードの回から呼ぶ。(頭の1行 or None, 失敗したか)。apply=False なら記録を書かない。"""
    try:
        r = run_trial(sample=False, state_dir=state_dir, today=today, env=env, record=apply,
                      trigger="monday_card", sb=sb)
    except Exception as e:  # noqa: BLE001 — 見回りの失敗でカードを止めない（失敗は #ops）
        print(f"❌ 113 見回り: {type(e).__name__}", file=sys.stderr)
        return None, True
    print(format_summary(r))
    if r["status"] == "skipped_disabled":
        return None, False
    if r["status"] == "failed":
        return None, True
    return r["head_line"], False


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
    mode = "記録" if r.get("mode") == "record" else "試運転 dry-run"
    head = f"【113 物件買進め確認係（{mode}）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    if s.get("stalled") is None:
        return head + "\n・案件を読めなかったため判定していない（停滞 0 件ではない）\n・失敗: " + "、".join(s.get("failures") or [])
    bp = s["by_priority"]
    return "\n".join([
        head,
        f"・対象 {s['targets']}件（対象外 {s['not_target']}件）｜停滞 {s['stalled']}件（高 {bp['high']}／中 {bp['mid']}／低 {bp['low']}）",
        f"・内訳: 次回確認日超過 {s['due']}／内見日超過 {s['viewing_overdue']}／動いた日が出せない {s['no_date']}",
        f"・失敗 {len(s['failures'])}件｜送信・投稿・削除は0"
        + ("｜記録 1行（deal_stall_113_runs）" if r.get("mode") == "record" and not s["failures"] else "｜表への書き込み 0"),
    ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rn = sub.add_parser("run", help="本番を1回（読んで Supabase に記録を1行。Slack なし）")
    rn.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    rn.add_argument("--today", help="基準日 YYYY-MM-DD（試し用）")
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
    if a.cmd == "run":
        result = run_trial(sample=False, state_dir=a.state_dir, today=today, record=True)
    else:
        result = run_trial(sample=a.sample, state_dir=a.state_dir, today=today)
    if result["status"] != "skipped_disabled":
        save_run(result, a.state_dir)
    print(format_summary(result))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())

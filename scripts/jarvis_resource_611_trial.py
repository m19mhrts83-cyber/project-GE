#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""611 リソース制約・配車係 — 週次フローの試運転（dry-run 専用・読むだけ・AI を呼ばない）。

  cd ~/git-repos
  python3 scripts/jarvis_resource_611_trial.py trial            # 使用量・社員登記・判断の記録を読む
  python3 scripts/jarvis_resource_611_trial.py trial --sample   # 架空の見本データで動かす
  python3 scripts/jarvis_resource_611_trial.py trial --reviews reviews.json   # レビュー結果を手で渡す（記録より優先）
  python3 scripts/jarvis_resource_611_trial.py status           # 直近の試運転の要約

守ること（試運転）:
  読むだけ。Slack に送らない・削除しない・お金に触れない・本番の表（Supabase）へ書かない・
  社員の定時や頻度を変えない。--post も --apply も無い。
  週のメモ（sync_meta に書く予定の行）と Slack の文面は、手元のファイルに出すだけ。
  読む物: ai-usage --json（枠の％。モデルは呼ばない）／agentTeam.json（社員の段階と定時）／
  各社員の flow.json（実行時に AI を呼ぶ工程があるか）／agent_weekly_activity/latest.json（起動回数）。
  判断の記録（owner_decisions・読むだけ）からレビュー結果と採用済みの判断。
  読めない時は「基準なし」とは扱わず「未確認」と出し、頻度の案は全員据置にする。
レビュー結果の記録の形（surface=agent_review・新しい行が優先。今回だけ＝7日で切れる）:
  python3 scripts/jarvis_owner_decision_log.py add --surface agent_review --employee 314 \
    --subject "頻度のレビュー" --scope once --final-text 動きすぎ      # 動きすぎ|足りない|意図OK。次回も使うなら --scope standing
記録: ~/.jarvis_state/611/（runs/<run_id>.json・.md・.slack.txt・.sync_meta.json・daily_log.jsonl・latest.json）。
停止: JARVIS_RESOURCE_611_DISABLE=1
既にある実装（この試運転は呼ばない・変えない）:
  jarvis_ai_usage_weekly.py（週次集計）／jarvis_ai_usage_watch.py（毎日の見張り）／
  jarvis_ai_dispatch_suggest.py（配車案）
工程番号は 611 の flow.json の n01〜n09 に合わせる。
閾値と増減の決め方は 2026-12-26 に松野さんが決めた（flow.json の decisions Q1〜Q6）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ai_usage_cli import fmt_age

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
HUB_REL = "docs/AIエージェントチーム"
DEFAULT_STATE = Path.home() / ".jarvis_state" / "611"
TEAM_JSON = REPO / "apps" / "jarvis-dashboard" / "data" / "agentTeam.json"
AI_USAGE_BIN = Path.home() / ".local" / "bin" / "ai-usage"
# 起動回数の写しは Mac の本体 checkout 側にある
ACTIVITY_CANDIDATES = [
    Path.home() / "git-repos" / ".jarvis_state" / "agent_weekly_activity" / "latest.json",
    REPO / ".jarvis_state" / "agent_weekly_activity" / "latest.json",
]

# flow.json decisions Q1=A（2026-12-26）。既存の週次集計と同じ値
WARN_PCT = 70.0
TIGHT_PCT = 90.0
USAGE_STALE_MIN = 180
ACTIVITY_STALE_DAYS = 8
# Cursor の控えは週1（土曜の Chrome 取得）でしか増えない。8日（週1＋余裕1日）以内は参考値として読めた扱い（仮置き）
CURSOR_RECORD_MAX_MIN = 8 * 24 * 60

# 枠: (ai-usage の道具, 窓)。週・月の枠だけを頻度の判断に使う
QUOTAS = [("claude", "weekly"), ("codex", "weekly"), ("cursor", "monthly"), ("antigravity", "weekly")]
# 社員登記の tool_assigned → 使う枠（仮置き）。gha・launchd などは AI の枠を持たない
TOOL_QUOTA = {"claude_code": "claude", "codex": "codex", "jarvis": "cursor"}
TOOL_LABEL = {"claude": "Claude 週", "codex": "Codex 週", "cursor": "Cursor 月", "antigravity": "Gemini 週"}
LEVEL_LABEL = {"tight": "逼迫", "warn": "注意", "ok": "余裕", "unknown": "不明"}
REVIEW_DOWN, REVIEW_UP, REVIEW_KEEP = "動きすぎ", "足りない", "意図OK"
ACTIVE_STATUS = ("運用", "運用確認")
REVIEW_SURFACE = "agent_review"
REVIEW_ONCE_DAYS = 7  # 「今回だけ」のレビューは次の週次まで（仮置き）
MEMO_KEY = "resource_611_weekly_memo"
DAILY_RE = re.compile(r"毎日|毎朝|毎時|平日|分ごと|\d+秒|JST（launchd）")

NOT_RUN = {
    "n05": "松野さんの判断（#consult は送らないので、この試運転では待たない）",
    "n08": "毎日の見張り（jarvis_ai_usage_watch.py・稼働中）はここから呼ばない",
    "n09": "配車案（jarvis_ai_dispatch_suggest.py・手動）はここから呼ばない",
}


def now_jst(override: str | None = None) -> datetime:
    if not override:
        return datetime.now(JST)
    t = datetime.fromisoformat(override)
    return t if t.tzinfo else t.replace(tzinfo=JST)


def truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes")


def load_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as e:
        return None, f"unreadable:{type(e).__name__}"


# ---------- n02 読む ----------
def read_usage() -> tuple[dict[str, Any] | None, str | None]:
    if not AI_USAGE_BIN.exists():
        return None, "ai-usage が無い"
    try:
        p = subprocess.run([str(AI_USAGE_BIN), "--json"], capture_output=True, text=True, timeout=90)
        if p.returncode != 0:
            return None, f"ai-usage exit={p.returncode}"
        d = json.loads(p.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return None, f"ai-usage を読めない:{type(e).__name__}"
    return (d, None) if isinstance(d, dict) else (None, "ai-usage の形が違う")


def read_employees(team_json: Path = TEAM_JSON) -> tuple[list[dict[str, Any]], str | None]:
    d, err = load_json(team_json)
    if d is None:
        return [], f"agentTeam.json {err}"
    agents = d.get("agents") or []
    agents = list(agents.values()) if isinstance(agents, dict) else agents
    return [a for a in agents if a.get("status") in ACTIVE_STATUS], None


def runtime_ai_of(path: str, hub: Path) -> str:
    """その社員の flow.json から、実行時に AI を呼ぶかを yes / no / unknown で返す。"""
    d, _ = load_json(hub / path / "flow.json")
    nodes = (d or {}).get("nodes") or []
    if not nodes:
        return "unknown"
    if any(n.get("runtime_ai") is True or n.get("actor") == "AI" for n in nodes):
        return "yes"
    if any(n.get("actor", "未確認") == "未確認" for n in nodes):
        return "unknown"
    return "no"


def read_activity(now: datetime, candidates: list[Path]) -> tuple[dict[str, dict[str, Any]], str | None]:
    for p in candidates:
        d, _ = load_json(p)
        if not d:
            continue
        rows = {str(a.get("id")): a for a in d.get("agents") or []}
        try:
            age = now - datetime.fromisoformat(d["generated_at"])
        except (KeyError, ValueError, TypeError):
            return rows, "起動回数の写しの日時が読めない"
        if age > timedelta(days=ACTIVITY_STALE_DAYS):
            return rows, f"起動回数の写しが{age.days}日前"
        return rows, None
    return {}, "起動回数の写しが無い"


def read_reviews(path: Path | None) -> tuple[dict[str, str] | None, str | None]:
    """{"314": "動きすぎ"} の形。渡されなければ未確認（None）。"""
    if path is None:
        return None, None
    d, err = load_json(path)
    if not isinstance(d, dict):
        return None, f"レビュー結果が読めない:{err or '形が違う'}"
    bad = sorted(k for k, v in d.items() if v not in (REVIEW_DOWN, REVIEW_UP, REVIEW_KEEP))
    return {k: v for k, v in d.items() if k not in bad}, (f"知らない語の行 {len(bad)}件は無視" if bad else None)


def read_decisions() -> tuple[list[dict[str, Any]] | None, str | None]:
    """判断の記録を読むだけ。読めない時は None と理由（基準なしとは扱わない）。"""
    try:
        import agent_decisions_sync as ads
        from jarvis_owner_decision_log import _load_env_file, without_undone

        # 判断の記録を書く側（jarvis_owner_decision_log.py）と同じ先を読む
        _load_env_file()
        profile = {"db": {"url_env": "JARVIS_SUPABASE_URL", "key_env": "JARVIS_SUPABASE_SERVICE_ROLE_KEY"}}
        rows = ads.fetch_rows(profile, query={
            "select": "id,surface,action,employee,final_text,payload,decided_at",
            "or": f"(surface.eq.{REVIEW_SURFACE},action.in.({ads.ADOPT},{ads.REVOKE},undone))",
        })
        return without_undone(rows), None
    except Exception as e:  # noqa: BLE001 — 読めなかったことを明示する
        return None, type(e).__name__  # 例外本文に URL や秘密が混ざることがある


def reviews_from_rows(rows: list[dict[str, Any]], now: datetime) -> tuple[dict[str, str], dict[str, int], int]:
    """(社員ID→レビュー語, 社員ID→decision_id, 知らない語の件数)。id が新しい行を優先。"""
    words: dict[str, str] = {}
    ids: dict[str, int] = {}
    bad = 0
    for r in sorted(rows, key=lambda x: int(x.get("id") or 0)):
        if r.get("surface") != REVIEW_SURFACE or r.get("action") != "decide":
            continue
        pl = r.get("payload") or {}
        m = re.match(r"\d{3}", str(r.get("employee") or ""))
        word = next((w for w in (REVIEW_DOWN, REVIEW_UP, REVIEW_KEEP)
                     if str(r.get("final_text") or "").strip().startswith(w)), None)
        if not m or not word:
            bad += 1
            continue
        if pl.get("scope") != "standing":
            try:
                at = datetime.fromisoformat(str(r.get("decided_at")).replace("Z", "+00:00"))
                expired = now - at > timedelta(days=REVIEW_ONCE_DAYS)
            except (ValueError, TypeError):
                bad += 1
                continue
            if expired:
                continue
        words[m.group()], ids[m.group()] = word, r.get("id")
    return words, ids, bad


def adopted_ids_of(rows: list[dict[str, Any]], agent: str = "611") -> list[int]:
    import agent_decisions_sync as ads

    return [x["decision_id"] for x in ads.adopted_by_agent(rows).get(agent, [])]


# ---------- n03 枠の逼迫 ----------
def level_of(pct: float | None) -> str:
    if pct is None:
        return "unknown"
    if pct >= TIGHT_PCT:
        return "tight"
    return "warn" if pct >= WARN_PCT else "ok"


def quota_rows(usage: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    rows = []
    for tool, window in QUOTAS:
        src = usage.get(tool) or {}
        w = src.get(window)
        if w is None and tool == "antigravity":
            w = next((b for b in src.get("buckets") or [] if b.get("window") == window), None)
        w = w or {}
        pct = w.get("used_percent")
        reset = w.get("resets_at_ts")
        age = src.get("age_min")
        stale = bool((age is not None and age > USAGE_STALE_MIN) or (reset and reset <= now.timestamp()))
        reference = bool(tool == "cursor" and pct is not None and age is not None
                         and USAGE_STALE_MIN < age <= CURSOR_RECORD_MAX_MIN
                         and not (reset and reset <= now.timestamp()))
        level = "unknown" if (pct is None or (stale and not reference)) else level_of(float(pct))
        rows.append({"quota": tool, "window": window, "used_percent": pct, "stale": stale, "level": level,
                     "reference": reference, "age_min": age,
                     "resets_at": datetime.fromtimestamp(reset, JST).isoformat(timespec="minutes") if reset else None})
    return rows


# ---------- n04 頻度の案 ----------
def propose(emp: dict[str, Any], ai: str, levels: dict[str, str], review: str | None,
            reviews_unread: bool = False, references: frozenset[str] = frozenset()) -> tuple[str, str]:
    """(減|増|据置, 理由1行)。案だけ。根拠が足りない時は据置。
    references の枠は古い記録（参考値）。減・増の根拠にしない。逼迫なら増を止めるのはそのまま（月の中で％は減らない）。"""
    if reviews_unread:
        return "据置", "レビューが読めない（未確認）"
    quota = TOOL_QUOTA.get(emp.get("tool_assigned") or "")
    level = levels.get(quota or "", "unknown")
    if review == REVIEW_DOWN:
        return "減", "レビュー: 動きすぎ"
    if review == REVIEW_UP:
        if ai == "yes" and level == "tight":
            return "据置", f"レビュー: 足りない。ただし{TOOL_LABEL[quota]}が逼迫"
        return "増", "レビュー: 足りない"
    if review == REVIEW_KEEP:
        return "据置", "レビュー: 意図OK"
    if ai == "no":
        return "据置", "実行時に AI を使わない（減らしても枠は空かない）"
    if ai == "unknown":
        return "据置", "AI を使うかが未確認"
    if quota is None:
        return "据置", "使う枠が特定できない"
    if level == "unknown":
        return "据置", f"{TOOL_LABEL[quota]}の値が読めない"
    if quota in references:
        return "据置", f"{TOOL_LABEL[quota]}は古い記録（参考値）"
    if level == "tight" and DAILY_RE.search(emp.get("schedule") or ""):
        return "減", f"{TOOL_LABEL[quota]}が逼迫し、毎日以上の頻度"
    return "据置", f"{TOOL_LABEL[quota]}は{LEVEL_LABEL[level]}"


# ---------- n06 週のメモ（sync_meta に書く予定の行。書かない） ----------
def memo_row(result: dict[str, Any], quotas: list[dict[str, Any]], at: datetime) -> dict[str, str]:
    value = {"run_id": result["run_id"], "status": result["status"],
             "quotas": [{k: q[k] for k in ("quota", "used_percent", "level", "stale", "reference", "age_min")}
                        for q in quotas],
             "proposals": result["summary"]["proposals"],
             "changes": [{"id": r["id"], "proposal": r["proposal"]} for r in result["table"]
                         if r["proposal"] != "据置"],
             "unconfirmed": result["gaps"]}
    return {"key": MEMO_KEY, "value": json.dumps(value, ensure_ascii=False), "updated_at": at.isoformat()}


# ---------- n07 文面（送らない） ----------
def render_ops(run_id: str, quotas: list[dict[str, Any]], gaps: list[str]) -> str:
    lines = [f"【611 リソース・週次】AI の枠（試運転・{run_id}）"]
    for i, q in enumerate(quotas, 1):
        pct = "—" if q["used_percent"] is None else f"{q['used_percent']:.0f}%"
        old = "・古い値" if q["stale"] else ""
        if q["quota"] == "cursor" and q["stale"] and q["used_percent"] is not None and q["age_min"] is not None:
            pct += f"（{fmt_age(q['age_min'])}の記録）"
            old = "・参考値" if q["reference"] else old
        lines.append(f"{i}. {TOOL_LABEL[q['quota']]}: {pct} {LEVEL_LABEL[q['level']]}{old}")
    if gaps:
        lines.append(f"{len(quotas) + 1}. 未確認 {len(gaps)}件（記録を参照）")
    return "\n".join(lines)


def render_consult(table: list[dict[str, Any]]) -> str | None:
    """減・増の案がある時だけ文面を作る（使用状況の文面は毎週作る・Q5=B）。"""
    changes = [r for r in table if r["proposal"] != "据置"]
    if not changes:
        return None
    lines = ["【611 頻度の案】変えるのは松野さんの OK の後（試運転・未送信）"]
    for i, r in enumerate(changes, 1):
        lines.append(f"{i}. {r['id']} {r['name']}: {r['proposal']}")
        lines.append(f"　{r['reason']}（今: {r['schedule'] or '定時なし'}）")
    lines += ["次: 人判断のみ", "担当メモ: ルール判定（AI なし）", "橋渡し: OK の番号だけ返してください"]
    return "\n".join(lines)


def render_memo(result: dict[str, Any]) -> str:
    """n06 週のメモ。state の下だけに置く。"""
    mode = "運用" if result.get("mode") == "run" else "試運転"
    lines = [f"# 611 週のメモ（{mode} {result['run_id']}）", "", result["ops_text"], "",
             "## 頻度の表", "", "| ID | 係 | 現状 | 提案 | 理由 | 直近の起動 |", "|---|---|---|---|---|---|"]
    for r in result["table"]:
        runs = "—" if r["runs"] is None else str(r["runs"])
        lines.append(f"| {r['id']} | {r['name']} | {(r['schedule'] or '—').replace('|', '／')} | {r['proposal']} "
                     f"| {r['reason']} | {runs} |")
    lines += ["", "## 未確認", ""] + [f"- {g}" for g in result["gaps"] or ["なし"]]
    if result.get("consult_text"):
        lines += ["", "## #consult の文面（送達は配信記録を参照）", "", result["consult_text"]]
    return "\n".join(lines) + "\n"


# ---------- 実行 ----------
def sample_inputs(now: datetime) -> dict[str, Any]:
    reset = now.timestamp() + 3 * 86400
    usage = {
        "claude": {"weekly": {"used_percent": 40, "resets_at_ts": reset}, "age_min": 1},
        "codex": {"weekly": {"used_percent": 95, "resets_at_ts": reset}, "age_min": 1},
        "cursor": {"monthly": {"used_percent": 75, "resets_at_ts": reset}, "age_min": 1},
        "antigravity": {"buckets": [{"window": "weekly", "used_percent": 0, "resets_at_ts": reset}], "age_min": 1},
    }
    emps = [
        {"id": "901", "name": "架空の毎日係", "tool_assigned": "codex", "schedule": "毎日09:00", "path": "x/901", "ai": "yes"},
        {"id": "902", "name": "架空の週次係", "tool_assigned": "claude_code", "schedule": "土曜09:00", "path": "x/902", "ai": "yes"},
        {"id": "903", "name": "架空の台本係", "tool_assigned": "gha", "schedule": "毎日07:00", "path": "x/903", "ai": "no"},
    ]
    return {"usage": usage, "employees": emps, "activity": {"901": {"runs": 7}}}


def run_trial(now: datetime, env: dict[str, str], *, sample: bool = False, reviews_path: Path | None = None,
              usage_path: Path | None = None, team_json: Path = TEAM_JSON, hub: Path | None = None,
              activity_paths: list[Path] | None = None, trigger: str = "手動（試運転・dry-run）",
              decisions_reader: Any = None) -> dict[str, Any]:
    run_id = "611-" + now.strftime("%Y%m%d-%H%M%S")
    base = {"run_id": run_id, "mode": "dry-run", "sample": sample, "started_at": now.isoformat(),
            "writes": "手元の記録だけ（Slack・Supabase・registry・定時は触らない）"}
    if truthy(env.get("JARVIS_RESOURCE_611_DISABLE")):
        return {**base, "status": "skipped_disabled",
                "steps": [{"step": "n01", "state": "executed", "trigger": trigger}]}
    hub = hub or REPO / HUB_REL
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "trigger": trigger}]
    gaps: list[str] = []
    failures: list[str] = []

    if sample:
        s = sample_inputs(now)
        usage, uerr, employees, eerr, activity, aerr = s["usage"], None, s["employees"], None, s["activity"], None
    else:
        if usage_path:
            usage, uerr = load_json(usage_path)
        else:
            usage, uerr = read_usage()
        employees, eerr = read_employees(team_json)
        activity, aerr = read_activity(now, ACTIVITY_CANDIDATES if activity_paths is None else activity_paths)
    # 見本は外を読まない（記録は空＝読めて0件）
    rows, derr = ([], None) if sample else (decisions_reader or read_decisions)()
    decisions = {"read": rows is not None, "adopted_611": [], "reviews_used": {}}
    reviews, rerr = read_reviews(reviews_path)
    if rows is None:
        gaps.append(f"判断の記録が読めない（未確認）: {derr}")
    else:
        decisions["adopted_611"] = adopted_ids_of(rows)
        if reviews_path is None:
            reviews, ids, bad = reviews_from_rows(rows, now)
            decisions["reviews_used"] = ids
            rerr = f"レビューの知らない形の行 {bad}件は無視" if bad else None
    if uerr or not isinstance(usage, dict):
        failures.append(f"使用量が読めない（{uerr or '形が違う'}）")
        usage = {}
    if eerr:
        failures.append(eerr)
    gaps += [g for g in (aerr, rerr) if g]
    if decisions["adopted_611"]:
        gaps.append(f"採用済みの判断 {len(decisions['adopted_611'])}件は自動では当てはめていない（decision_id は記録）")
    steps.append({"step": "n02", "state": "executed", "employees": len(employees),
                  "usage_read": bool(usage), "reviews_read": reviews is not None,
                  "decisions_read": rows is not None})

    quotas = quota_rows(usage, now)
    levels = {q["quota"]: q["level"] for q in quotas}
    gaps += [f"{TOOL_LABEL[q['quota']]}の値が{'古い' if q['stale'] else '無い'}" for q in quotas if q["level"] == "unknown"]
    steps.append({"step": "n03", "state": "executed", "quotas": quotas,
                  "thresholds": {"warn": WARN_PCT, "tight": TIGHT_PCT}})

    references = frozenset(q["quota"] for q in quotas if q["reference"])
    table = []
    for emp in sorted(employees, key=lambda e: str(e.get("id"))):
        eid = str(emp.get("id"))
        ai = emp.get("ai") or runtime_ai_of(str(emp.get("path") or ""), hub)
        proposal, reason = propose(emp, ai, levels, (reviews or {}).get(eid), reviews_unread=reviews is None,
                                   references=references)
        table.append({"id": eid, "name": emp.get("name"), "schedule": emp.get("schedule") or "",
                      "tool": emp.get("tool_assigned") or "", "runtime_ai": ai, "proposal": proposal,
                      "reason": reason, "runs": (activity.get(eid) or {}).get("runs")})
    steps.append({"step": "n04", "state": "executed", "rows": len(table)})

    consult = render_consult(table)
    ops = render_ops(run_id, quotas, gaps)
    steps.append({"step": "n06", "state": "executed", "note": f"sync_meta の {MEMO_KEY} に書く予定の行を手元に出しただけ"})
    steps.append({"step": "n07", "state": "executed", "sent": False, "note": "文面を作っただけ"})
    steps += [{"step": n, "state": "not_run", "reason": why} for n, why in NOT_RUN.items()]
    steps.sort(key=lambda x: x["step"])

    unread_quota = any(q["level"] == "unknown" for q in quotas)
    status = "failed" if failures else ("partial" if (unread_quota or aerr or reviews is None or rerr) else "ok")
    counts = {k: sum(1 for r in table if r["proposal"] == k) for k in ("減", "増", "据置")}
    result = {**base, "status": status, "failures": failures, "gaps": gaps, "steps": steps, "table": table,
              "summary": {"employees": len(table), "proposals": counts,
                          "tight": [q["quota"] for q in quotas if q["level"] == "tight"]},
              "decisions": decisions, "ops_text": ops, "consult_text": consult}
    result["sync_meta_row"] = memo_row(result, quotas, now)
    return result


def save_run(result: dict[str, Any], state_dir: Path) -> Path:
    runs = state_dir / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    body = json.dumps(result, ensure_ascii=False, indent=2)
    p = runs / f"{result['run_id']}.json"
    p.write_text(body, encoding="utf-8")
    if "table" in result:
        (runs / f"{result['run_id']}.md").write_text(render_memo(result), encoding="utf-8")
        state = "送達は配信記録を参照" if result.get("mode") == "run" else "未送信"
        slack = [f"#ops（毎週・{state}）\n{result['ops_text']}"]
        if result.get("consult_text"):
            slack.append(f"#consult（{state}）\n{result['consult_text']}")
        (runs / f"{result['run_id']}.slack.txt").write_text("\n\n".join(slack) + "\n", encoding="utf-8")
        (runs / f"{result['run_id']}.sync_meta.json").write_text(
            json.dumps(result["sync_meta_row"], ensure_ascii=False, indent=2), encoding="utf-8")
    if not result.get("sample") and "table" in result:
        (state_dir / "latest.json").write_text(body, encoding="utf-8")
    with (state_dir / "daily_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": result["run_id"], "status": result["status"], "sample": result.get("sample"),
                            "summary": result.get("summary")}, ensure_ascii=False) + "\n")
    return p


def format_summary(r: dict[str, Any]) -> str:
    mode = "運用" if r.get("mode") == "run" else "試運転 dry-run"
    head = f"【611 リソース制約・配車係（{mode}）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    s = r["summary"]
    c = s["proposals"]
    return "\n".join([
        head,
        f"・社員 {s['employees']}件｜案 減{c['減']}・増{c['増']}・据置{c['据置']}",
        f"・逼迫の枠: {'、'.join(TOOL_LABEL[t] for t in s['tight']) or 'なし'}",
        f"・未確認 {len(r['gaps'])}件｜失敗 {len(r['failures'])}件｜" +
        ("送達は配信記録を参照・頻度変更0" if r.get("mode") == "run" else "送信0・変更0"),
    ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="611 週次フロー（試運転・読むだけ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trial", help="試運転を1回（dry-run）")
    t.add_argument("--sample", action="store_true", help="架空の見本データで動かす")
    t.add_argument("--reviews", type=Path, help='レビュー結果の JSON {"社員ID": "動きすぎ|足りない|意図OK"}')
    t.add_argument("--usage-json", type=Path, help="ai-usage --json の写し（テスト用）")
    t.add_argument("--state-dir", type=Path, default=Path(os.environ.get("RESOURCE611_STATE_DIR", DEFAULT_STATE)))
    t.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    t.add_argument("--json", action="store_true")
    s = sub.add_parser("status", help="直近の試運転の要約")
    s.add_argument("--state-dir", type=Path, default=Path(os.environ.get("RESOURCE611_STATE_DIR", DEFAULT_STATE)))
    a = ap.parse_args(argv)

    if a.cmd == "status":
        d, err = load_json(a.state_dir / "latest.json")
        if d is None:
            print(f"試運転の記録なし（{err}）")
            return 1
        print(format_summary(d))
        return 0

    result = run_trial(now_jst(a.now), dict(os.environ), sample=a.sample, reviews_path=a.reviews,
                       usage_path=a.usage_json)
    path = save_run(result, a.state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else format_summary(result))
    print(f"記録: {path}", file=sys.stderr)
    return 0 if result["status"] in ("ok", "partial", "skipped_disabled") else 1


if __name__ == "__main__":
    sys.exit(main())

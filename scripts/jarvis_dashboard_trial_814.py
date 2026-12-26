#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""814 Jarvisダッシュボード更新係 — 試運転（dry-run 専用・読むだけ）。

  cd ~/git-repos
  python3 scripts/jarvis_dashboard_trial_814.py trial              # push ログ・画面別の鮮度・agent-team を読んで判定
  python3 scripts/jarvis_dashboard_trial_814.py trial --no-remote  # Supabase を読まない（ローカルだけ）
  python3 scripts/jarvis_dashboard_trial_814.py trial --sample     # 架空の値で動かす（ネット・Supabase に出ない）
  python3 scripts/jarvis_dashboard_trial_814.py status             # 直近の試運転の要約

守ること（試運転）:
  読むだけ。Slack に送らない・削除しない・お金に触れない・Supabase へ書かない（select だけ）。
  既存の push（jarvis_dashboard_push.py・launchd dashboard-push 12:30）と
  点検（jarvis_ui_cycle_814_815.py）は呼ばない・変えない。--apply / --post は存在しない。
  読む物: (1) ~/Library/Logs/jarvis_dashboard/push_*.log（Mac のローカル）
          (2) sync_meta の画面別 *_pushed_at（Supabase を select するだけ。鍵が無ければ「未確認」）
          (3) apps/jarvis-dashboard/data/agentTeamSyncState.json（リポ内のファイル）
  読めない・見つからない時は OK 扱いにせず「未確認（unknown）」にして partial/failed に出す
  （読取失敗を「基準なし」「問題なし」と見なさない）。
  画面の目安（30h・お金系48h・Q2=A）と /agent-team の 8日（Q4=A）は決定済み。ほかの閾値は仮置き（flow.json の decisions）。
記録: ~/git-repos/.jarvis_state/814/（trial.log・runs/<run_id>.json・latest.json）。画面名・時刻・件数・状態だけ。
停止: JARVIS_UI_CYCLE_DISABLE=1（既存と共通）／JARVIS_DASHBOARD_TRIAL_814_DISABLE=1
正本: docs/AIエージェントチーム/800_俯瞰UI・投影更新室/814_Jarvisダッシュボード更新係/CLAUDE.md
工程番号は同フォルダ flow.json の n01〜n13 に合わせる（動かした所だけ executed。他は not_run）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / "git-repos" / ".jarvis_state" / "814"
DEFAULT_PUSH_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_dashboard"
AGENT_TEAM_STATE = REPO / "apps" / "jarvis-dashboard" / "data" / "agentTeamSyncState.json"

# 画面ごとの鮮度の目安（Q2=A・2026-12-25 松野さん決定）。毎日 12:30 更新なので 30h で1日抜けに気づく。
# お金系は週末の抜けを許して 48h。どの画面がお金系かはここ（MONEY_SCREEN_IDS）だけで決める。
# Mac 内の試運転も GHA の外側の番人もこの SCREENS を使う。
FRESH_MAX_H = 30
MONEY_FRESH_MAX_H = 48
MONEY_SCREEN_IDS = frozenset({"finance", "subscriptions"})
# key は sync_meta.key。push が書く *_pushed_at を読み戻す。
SCREENS: list[dict[str, Any]] = [
    {"id": i, "label": label, "key": f"{i}_pushed_at",
     "max_h": MONEY_FRESH_MAX_H if i in MONEY_SCREEN_IDS else FRESH_MAX_H}
    for i, label in (
        ("triage", "triage（メール振り分け）"),
        ("watch", "watch（見張り）"),
        ("cards", "cards（要確認カード）"),
        ("finance", "finance（お金）"),
        ("subscriptions", "subscriptions（定額）"),
    )
]
# /agent-team は GHA の週1同期。8日まで（Q4=A・2026-12-26 松野さん決定）。試運転も外側の番人もこの1か所を使う。
AGENT_TEAM_MAX_H = 24 * 8
PUSH_GAP_DAYS = 3  # 直近何日の push ログを数えるか（仮置き）
MISSING_DAYS_ALERT = 1  # 抜けた日がこれ以上で「外側の番人」なら #ops 対象（仮置き）

NOT_RUN = {
    "n02": "外側の番人（GHA 朝）は未実装の案。登録しない（Q1）",
    "n04": "push 本体（jarvis_dashboard_push.py）は呼ばない",
    "n05": "既存の点検（jarvis_ui_cycle_814_815.py）は呼ばない・変えない",
    "n11": "Slack #ops は送信しない（試運転）。出すはずだったかだけ記録",
    "n12": "人が見る",
    "n13": "週1 #report の生存確認は案（Q5）。送らない",
}

# 分類名（判定の言葉）
OK, STALE, UNKNOWN = "ok", "stale", "unknown"


def now_jst(override: str | None = None) -> datetime:
    return datetime.fromisoformat(override) if override else datetime.now(JST)


def load_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as e:
        return None, f"unreadable:{type(e).__name__}"


def parse_ts(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    v = value.strip().replace("Z", "+00:00")
    # Python 3.9 の fromisoformat は「小数が3桁・6桁以外」「+0900（コロン無し）」を読めない。
    # Supabase の updated_at は末尾の 0 を落とす（例 .45606）ため、正規化してから読む。
    m = re.match(r"^(.*?T\d{2}:\d{2}:\d{2})(?:\.(\d+))?([+-]\d{2}):?(\d{2})?$", v)
    if m:
        head, frac, tzh, tzm = m.groups()
        v = head + ("." + (frac + "000000")[:6] if frac else "") + f"{tzh}:{tzm or '00'}"
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


# ---------- n03 停止スイッチ ----------
def step_stop_switch(env: dict[str, str]) -> dict[str, Any]:
    names = sorted(k for k in ("JARVIS_UI_CYCLE_DISABLE", "JARVIS_DASHBOARD_TRIAL_814_DISABLE")
                   if env.get(k, "").strip() in ("1", "true", "yes"))
    return {"step": "n03", "state": "executed", "disabled_switches": names, "ok": not names}


# ---------- n06 push 実行ログの点検（ローカル） ----------
_LOG_NAME = re.compile(r"^push_(\d{8})_(\d{6})\.log$")
_COUNTS = re.compile(r"^\{.*\"triage\".*\}$")


def inspect_push_log(path: Path) -> dict[str, Any]:
    """1本の push ログを読む。0バイト・終了行なし（途中で止まった）・終了コードを見る。"""
    info: dict[str, Any] = {"name": path.name, "bytes": 0, "end_exit": None, "has_end": False,
                            "push_ok": None, "counts": None}
    try:
        info["bytes"] = path.stat().st_size
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        info["error"] = type(e).__name__
        return info
    for line in text.splitlines():
        m = re.match(r"^# end exit=(\d+)", line)
        if m:
            info["has_end"] = True
            info["end_exit"] = int(m.group(1))
        if line.startswith("# push: ok"):
            info["push_ok"] = True
        if _COUNTS.match(line.strip()):
            try:
                info["counts"] = json.loads(line.strip())
            except ValueError:
                pass
    return info


def step_push_logs(log_dir: Path, now: datetime, days: int = PUSH_GAP_DAYS) -> dict[str, Any]:
    """直近 days 日（今日を含む）の push ログを数え、抜けた日・0バイト・途中停止を出す。"""
    if not log_dir.is_dir():
        return {"step": "n06", "state": "executed", "verdict": UNKNOWN,
                "problems": [f"push ログのフォルダが読めない（{log_dir.name}）"], "days": []}
    by_day: dict[str, list[Path]] = {}
    for p in log_dir.glob("push_*.log"):
        m = _LOG_NAME.match(p.name)
        if m:
            by_day.setdefault(m.group(1), []).append(p)
    days_out: list[dict[str, Any]] = []
    problems: list[str] = []
    missing: list[str] = []
    for i in range(days):
        d = (now - timedelta(days=i)).strftime("%Y%m%d")
        files = sorted(by_day.get(d, []))
        today = i == 0
        if not files:
            # 今日は 12:30 前なら「まだ」。12:30 を過ぎてから無ければ抜け
            if today and (now.hour, now.minute) < (13, 0):
                days_out.append({"date": d, "status": "pending", "logs": 0})
                continue
            missing.append(d)
            days_out.append({"date": d, "status": "missing", "logs": 0})
            continue
        infos = [inspect_push_log(p) for p in files]
        # その日のうち「完走した本線ログ」があれば良い（手動の再実行が後ろに付くことがある）
        done = [x for x in infos if x["has_end"] and x["end_exit"] == 0]
        empty = [x for x in infos if x["bytes"] == 0]
        if done:
            status = OK
        elif all(x["bytes"] == 0 for x in infos):
            status = "empty"
        elif any(not x["has_end"] for x in infos):
            status = "no_end"  # 途中で止まり、終了行まで届いていない（push の失敗は bad_exit）
        else:
            status = "bad_exit"
        if status != OK:
            problems.append(f"{d}: push ログ {status}")
        days_out.append({"date": d, "status": status, "logs": len(files), "empty_logs": len(empty),
                         "last": infos[-1]["name"], "counts": (done[-1] if done else infos[-1]).get("counts")})
    if missing:
        problems.append(f"push ログが無い日: {', '.join(missing)}（Mac 停止か未実行）")
    verdict = OK if not problems else STALE
    return {"step": "n06", "state": "executed", "verdict": verdict, "problems": problems,
            "missing_days": missing, "days": days_out}


# ---------- n07 画面別の鮮度（sync_meta 読み戻し） ----------
def fetch_sync_meta_remote(env: dict[str, str]) -> tuple[dict[str, str] | None, str]:
    """sync_meta を select するだけ（書かない）。鍵が無い・読めない時は (None, 理由)。"""
    url = (env.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (env.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        return None, "鍵なし（JARVIS_SUPABASE_URL / SERVICE_ROLE_KEY が未設定）"
    try:
        from supabase import create_client  # type: ignore

        sb = create_client(url, key)
        keys = [s["key"] for s in SCREENS]
        res = sb.table("sync_meta").select("key,value,updated_at").in_("key", keys).execute()
        return {r["key"]: (r.get("updated_at") or r.get("value") or "") for r in (res.data or [])}, "ok"
    except Exception as e:  # noqa: BLE001 — 種類だけ記録（値・URL は出さない）
        return None, f"読めない:{type(e).__name__}"


def step_screens(meta: dict[str, str] | None, reason: str, now: datetime,
                 screens: list[dict[str, Any]] = SCREENS) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    if meta is None:
        # 読めなかった＝「問題なし」ではない。全画面を未確認にする
        for s in screens:
            rows.append({"id": s["id"], "key": s["key"], "status": UNKNOWN, "max_h": s["max_h"],
                         "age_h": None, "reason": reason})
        return {"step": "n07", "state": "executed", "verdict": UNKNOWN,
                "problems": [f"画面別の鮮度を読めない（{reason}）"], "screens": rows}
    for s in screens:
        ts = parse_ts(meta.get(s["key"]))
        if ts is None:
            rows.append({"id": s["id"], "key": s["key"], "status": UNKNOWN, "max_h": s["max_h"],
                         "age_h": None, "reason": "sync_meta にキーが無い・時刻が読めない"})
            problems.append(f"{s['id']}: 時刻が読めない")
            continue
        age_h = round((now - ts.astimezone(JST)).total_seconds() / 3600, 1)
        status = OK if age_h <= s["max_h"] else STALE
        rows.append({"id": s["id"], "key": s["key"], "status": status, "max_h": s["max_h"],
                     "age_h": age_h, "at": ts.astimezone(JST).isoformat(timespec="seconds")})
        if status == STALE:
            problems.append(f"{s['id']}: 約{age_h:.0f}h 前（目安 {s['max_h']}h）")
    bad = [r for r in rows if r["status"] != OK]
    verdict = OK if not bad else (UNKNOWN if all(r["status"] == UNKNOWN for r in bad) and len(bad) == len(rows)
                                  else STALE)
    return {"step": "n07", "state": "executed", "verdict": verdict, "problems": problems, "screens": rows}


# ---------- n08 /agent-team の鮮度 ----------
def step_agent_team(path: Path, now: datetime, max_h: int = AGENT_TEAM_MAX_H) -> dict[str, Any]:
    d, err = load_json(path)
    if d is None:
        return {"step": "n08", "state": "executed", "verdict": UNKNOWN,
                "problems": [f"agentTeamSyncState.json が読めない（{err}）"], "age_h": None}
    ts = parse_ts(d.get("checked_at")) or parse_ts(d.get("updated"))
    if ts is None:
        return {"step": "n08", "state": "executed", "verdict": UNKNOWN,
                "problems": ["agentTeamSyncState.json に時刻が無い"], "age_h": None}
    age_h = round((now - ts.astimezone(JST)).total_seconds() / 3600, 1)
    ok = age_h <= max_h
    return {"step": "n08", "state": "executed", "verdict": OK if ok else STALE,
            "problems": [] if ok else [f"/agent-team の同期が約{age_h / 24:.0f}日前（目安 {max_h // 24}日）"],
            "age_h": age_h, "max_h": max_h, "result": d.get("result"), "by": d.get("by")}


# ---------- 判定 ----------
def judge(n06: dict[str, Any], n07: dict[str, Any], n08: dict[str, Any]) -> dict[str, Any]:
    verdicts = {"n06": n06["verdict"], "n07": n07["verdict"], "n08": n08["verdict"]}
    stale = [k for k, v in verdicts.items() if v == STALE]
    unknown = [k for k, v in verdicts.items() if v == UNKNOWN]
    problems = n06["problems"] + n07["problems"] + n08["problems"]
    if stale:
        status = "failed"
    elif unknown:
        status = "partial"  # 読めない所がある＝完全な成功にしない
    else:
        status = "ok"
    # 外側の番人が見るはずの「止まった日」は n06 の missing_days。今の点検では気づけない
    gap = len(n06.get("missing_days") or [])
    would_notify = status == "failed" or gap >= MISSING_DAYS_ALERT
    return {"status": status, "verdicts": verdicts, "problems": problems,
            "would_notify_ops": would_notify, "missing_days": gap,
            "why_existing_check_would_miss": gap >= MISSING_DAYS_ALERT}


def run_trial(state_dir: Path, now: datetime, env: dict[str, str], *, sample: bool = False,
              remote: bool = True, log_dir: Path = DEFAULT_PUSH_LOG_DIR,
              agent_team_path: Path = AGENT_TEAM_STATE,
              fetch_meta: Callable[[dict[str, str]], tuple[dict[str, str] | None, str]] | None = None,
              trigger: str = "手動（試運転・dry-run）") -> dict[str, Any]:
    run_id = now.strftime("%Y%m%dT%H%M%S") + ("-sample" if sample else "")
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "trigger": trigger,
                              "note": "手動起動。本来の launchd 12:30（本番の投影）は動かさない"}]
    base = {"run_id": run_id, "mode": "dry-run", "sample": sample, "started_at": now.isoformat(),
            "writes": "Supabase・Slack・既存 logs/・launchd/GHA には何も書かない／送らない"}
    sw = step_stop_switch(env)
    steps.append(sw)
    if not sw["ok"]:
        return {**base, "status": "skipped_disabled", "summary": {"problems": []}, "steps": steps}

    if sample:
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="814_sample_"))
        for i in range(PUSH_GAP_DAYS):
            d = (now - timedelta(days=i)).strftime("%Y%m%d")
            (tmp / f"push_{d}_123005.log").write_text(
                '{"triage": 10, "watch": 2}\n# push: ok\n# end exit=0\n', encoding="utf-8")
        log_dir = tmp
        iso = (now - timedelta(hours=3)).isoformat()
        meta: dict[str, str] | None = {s["key"]: iso for s in SCREENS}
        reason = "ok(sample)"
        at = tmp / "agentTeamSyncState.json"
        at.write_text(json.dumps({"checked_at": (now - timedelta(days=2)).isoformat()}), encoding="utf-8")
        agent_team_path = at
    elif remote:
        meta, reason = (fetch_meta or fetch_sync_meta_remote)(env)
    else:
        meta, reason = None, "読まない指定（--no-remote）"

    n06 = step_push_logs(log_dir, now)
    n07 = step_screens(meta, reason, now)
    n08 = step_agent_team(agent_team_path, now)
    steps += [n06, n07, n08]
    for n, why in NOT_RUN.items():
        steps.append({"step": n, "state": "not_run", "reason": why})
    j = judge(n06, n07, n08)
    steps.append({"step": "n09", "state": "executed", **{k: j[k] for k in ("status", "verdicts")}})
    steps.append({"step": "n10", "state": "executed", "note": "~/git-repos/.jarvis_state/814/trial.log へ追記"})
    steps.sort(key=lambda s: s["step"])
    summary = {"problems": j["problems"], "verdicts": j["verdicts"], "would_notify_ops": j["would_notify_ops"],
               "missing_days": j["missing_days"],
               "why_existing_check_would_miss": j["why_existing_check_would_miss"],
               "screens_ok": sum(1 for r in n07["screens"] if r["status"] == OK),
               "screens_total": len(n07["screens"]),
               "remote": reason}
    return {**base, "status": j["status"], "summary": summary, "steps": steps}


def save_run(result: dict[str, Any], state_dir: Path) -> Path:
    (state_dir / "runs").mkdir(parents=True, exist_ok=True)
    p = state_dir / "runs" / f"{result['run_id']}.json"
    p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not result.get("sample") and result["status"] != "skipped_disabled":
        (state_dir / "latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with (state_dir / "trial.log").open("a", encoding="utf-8") as f:
        f.write(f"{result['started_at']} {format_summary(result)}\n")
    return p


def format_summary(r: dict[str, Any]) -> str:
    s = r.get("summary") or {}
    head = f"【814 Jarvisダッシュボード更新係（試運転 dry-run）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    lines = [head,
             f"・画面の鮮度 {s.get('screens_ok')}/{s.get('screens_total')} 件OK｜読み戻し: {s.get('remote')}",
             f"・判定 push ログ={s['verdicts']['n06']}｜画面別={s['verdicts']['n07']}｜agent-team={s['verdicts']['n08']}",
             f"・抜けた日 {s.get('missing_days')}｜#ops に出すはず: {'はい' if s.get('would_notify_ops') else 'いいえ'}"
             f"｜今の点検は見逃す: {'はい' if s.get('why_existing_check_would_miss') else 'いいえ'}｜送信0・書き込み0"]
    lines += [f"  - {p}" for p in s.get("problems") or []]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="814 Jarvisダッシュボード更新（試運転・読むだけ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trial", help="試運転を1回（dry-run）")
    t.add_argument("--sample", action="store_true", help="架空の値で動かす（ネット・Supabase に出ない）")
    t.add_argument("--no-remote", action="store_true", help="Supabase を読まない")
    t.add_argument("--state-dir", type=Path, default=Path(os.environ.get("DASH814_STATE_DIR", DEFAULT_STATE)))
    t.add_argument("--log-dir", type=Path, default=DEFAULT_PUSH_LOG_DIR)
    t.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    t.add_argument("--json", action="store_true")
    s = sub.add_parser("status", help="直近の試運転の要約")
    s.add_argument("--state-dir", type=Path, default=Path(os.environ.get("DASH814_STATE_DIR", DEFAULT_STATE)))
    a = ap.parse_args(argv)

    if a.cmd == "status":
        d, err = load_json(a.state_dir / "latest.json")
        if d is None:
            print(f"試運転の記録なし（{err}）")
            return 1
        print(format_summary(d))
        return 0

    env = dict(os.environ)
    if not a.sample and not a.no_remote:
        # 鍵は読むだけ（値は出さない）。未設定ならそのまま「未確認」になる
        pf = REPO / ".env.jarvis_private"
        if not (env.get("JARVIS_SUPABASE_URL") and env.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")) and pf.is_file():
            for line in pf.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^(?:export\s+)?(JARVIS_SUPABASE_URL|JARVIS_SUPABASE_SERVICE_ROLE_KEY)=(.*)$", line.strip())
                if m:
                    env[m.group(1)] = m.group(2).strip().strip("'\"")
    now = now_jst(a.now)
    a.state_dir.mkdir(parents=True, exist_ok=True)
    result = run_trial(a.state_dir, now, env, sample=a.sample, remote=not a.no_remote, log_dir=a.log_dir)
    path = save_run(result, a.state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else format_summary(result))
    print(f"記録: {path}", file=sys.stderr)
    return 0 if result["status"] in ("ok", "partial", "skipped_disabled") else 1


if __name__ == "__main__":
    sys.exit(main())

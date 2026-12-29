#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""714 議事録整理係 — 通しの試運転（dry-run 専用・読むだけ・AI を呼ばない）。

  cd ~/git-repos && set -a; source .env.jarvis_private; set +a
  python3 scripts/jarvis_minutes_714_trial.py trial            # 直近の scan の控えを読む
  python3 scripts/jarvis_minutes_714_trial.py trial --sample   # 架空の見本で n01〜n07 を通す
  python3 scripts/jarvis_minutes_714_trial.py status           # 直近の試運転の要約

守ること（試運転）:
  Genspark を呼ばない（714 の scan が残した控えを読む）。Notion へ書かない。312 の送り待ちの箱と
  本番の表へ書かない。Slack に送らない・削除しない・お金に触れない。--apply も --post も無い。
  Notion に作る予定のページと 312 へ渡す予定の候補は、手元のファイルに出すだけ。
  通信は読むだけの2つ（判断の記録・読み替え辞書）。--sample では通信しない。
  読めない時は「候補なし」「基準なし」と扱わず、失敗か未確認と出す。
記録: ~/.jarvis_state/714/（runs/<run_id>/ 一式・daily_log.jsonl・latest.json。会議の中身を含むので本人だけが読める権限）。
停止: JARVIS_MEETING_MINUTES_CURATE_DISABLE=1 か state の disabled（本線と同じ）。
工程番号は 714 の flow.json の n01〜n07 に合わせる。出す範囲（14日・5件）は仮置き（flow.json の Q1）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_meeting_minutes_curate as curate  # noqa: E402
import jarvis_meeting_todo as mt  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
# 本物の控えと非公開設定は Mac の本体 checkout にある（worktree から動かしても同じ物を読む）
MAIN = Path.home() / "git-repos"
DEFAULT_STATE_DIR = Path.home() / ".jarvis_state" / "714"
WINDOW_DAYS = 14  # 仮置き（Q1）
LIMIT = 5         # 仮置き（Q1）

SAMPLE_ID = "sample-meeting-1"
SAMPLE_BODY = "## ひとことで\n架空の打ち合わせ\n## 決まったこと\n見本の確認を進める\n## ToDo\n本人A: 見本を確認する\n## 次回\n未定"


def default_input(name: str) -> Path:
    main = MAIN / name
    return main if main.exists() else REPO / name


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def dump(path: Path, data: Any) -> None:
    write_private(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def make_sample(root: Path, now: datetime) -> tuple[Path, Path, Path]:
    """架空の控え・整理済み本文・本人表記を作る（実在の会議・人は使わない）。"""
    day = now.date().isoformat()
    state = root / "curate.json"
    dump(state, {"saved": {}, "last_scan_at": now.isoformat(), "proposals": [
        {"meeting_id": SAMPLE_ID, "title": "架空の打ち合わせ（融資）", "created": day, "score": 6,
         "summary_preview": "見本", "reasons": ["見本"]},
        {"meeting_id": "sample-family", "title": "架空の家族会議", "created": day, "score": 6},
        {"meeting_id": "sample-old", "title": "架空の古い会議", "created": "2000-01-01", "score": 6},
    ]})
    prepared_dir = root / "prepared"
    dump(prepared_dir / prepared_name(SAMPLE_ID), {
        "meeting_id": SAMPLE_ID, "extracted": True, "body": SAMPLE_BODY, "candidates": [
            {"todo": "見本を確認する", "assignee": "本人A", "evidence": "本人Aが確認すると発言"},
            {"todo": "見本を送る", "assignee": "Speaker 2", "evidence": "担当は話者番号だけ"},
        ]})
    owner = root / "owner.json"
    dump(owner, {"version": 1, "owner_aliases": ["本人A"], "other_aliases": [], "meetings": {}})
    return state, prepared_dir, owner


def prepared_name(meeting_id: str) -> str:
    return curate._prepared_path(meeting_id).name


def pick(state: dict[str, Any], now: datetime, days: int, limit: int) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """控えの候補から、今回人に見せる分を選ぶ（保存済み・家族会議・古い物を外し、点数→新しい順）。"""
    saved = state.get("saved") or {}
    since = (now - timedelta(days=days)).date().isoformat()
    counts = {"proposals": 0, "saved": 0, "family": 0, "old_or_no_date": 0, "not_shown_by_limit": 0}
    keep = []
    for p in state.get("proposals") or []:
        counts["proposals"] += 1
        if p.get("meeting_id") in saved:
            counts["saved"] += 1
        elif curate.FAMILY_RE.search(f"{p.get('title', '')}\n{p.get('summary_preview', '')}"):
            counts["family"] += 1
        elif not str(p.get("created") or "")[:10] >= since:
            counts["old_or_no_date"] += 1
        else:
            keep.append(p)
    keep.sort(key=lambda p: str(p.get("created") or ""), reverse=True)
    keep.sort(key=lambda p: -int(p.get("score") or 0))
    counts["not_shown_by_limit"] = max(0, len(keep) - limit)
    return keep[:limit], counts


def read_decisions() -> tuple[list[int] | None, str | None]:
    """714 の判断の記録の id を読むだけ（試運転は自動で当てはめない）。読めない時は None。"""
    try:
        import agent_decisions_sync as ads
        from jarvis_owner_decision_log import _load_env_file, without_undone

        _load_env_file()
        profile = {"db": {"url_env": "JARVIS_SUPABASE_URL", "key_env": "JARVIS_SUPABASE_SERVICE_ROLE_KEY"}}
        rows = without_undone(ads.fetch_rows(profile, query={
            "select": "id,surface,action,employee,payload,decided_at", "employee": "like.714*"}))
        return [r.get("id") for r in rows], None
    except Exception as e:  # noqa: BLE001 — 読めなかったことを明示する
        return None, type(e).__name__


def step(steps: list[dict[str, Any]], node: str, status: str, note: str) -> None:
    steps.append({"node": node, "status": status, "note": note})


def build_meeting(p: dict[str, Any], prepared_dir: Path, out: Path, *, voice: bool) -> dict[str, Any]:
    """1会議ぶんの n04〜n06。整理済み本文が無ければ「整理待ち」で止める。"""
    mid = str(p.get("meeting_id") or "")
    path = prepared_dir / prepared_name(mid)
    if not path.is_file():
        return {"meeting_id": mid, "title": p.get("title"), "status": "waiting_curate"}
    try:
        art = mt.prepared(mt.load_json(path), mid)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"meeting_id": mid, "title": p.get("title"), "status": "failed", "error": type(e).__name__}
    day = str(p.get("created") or "")[:10]
    body, title, vfix = curate._voice_fix(art["body"], f"[SB] {day} {p.get('title')}", count=False, enabled=voice)
    title = title[:200]
    try:
        children = curate._page_children(body, mid, str(p.get("project_url") or ""))
    except ValueError as e:
        return {"meeting_id": mid, "title": p.get("title"), "status": "failed", "error": str(e)}
    name = hashlib.sha256(mid.encode()).hexdigest()[:12]
    cands = art["candidates"]
    handoff = [c for c in cands if c["status"] == "queued"]
    held = [c for c in cands if c["status"] != "queued"]
    write_private(out / f"{name}_approval.md",
                  f"# Notion に残すか（承認待ち・未保存）\n\n{title}\n\n{body}\n\n"
                  f"本人の やる事の候補 {len(handoff)} 件／保留・他の人 {len(held)} 件\n")
    dump(out / f"{name}_notion.dryrun.json", {"written": False, "title": title, "children": children})
    dump(out / f"{name}_handoff312.dryrun.json", {
        "written": False, "condition": "Notion 保存の了承と保存成功の後だけ",
        "queued": handoff, "held_or_excluded": held})
    return {"meeting_id": mid, "title": title, "status": "waiting_approval", "blocks": len(children),
            "queued": len(handoff), "held": len(held),
            "held_reasons": sorted({c["owner_resolution"]["reason"] for c in held}),
            "voice_fix": vfix.get("status")}


def run_trial(now: datetime, *, state_path: Path, prepared_dir: Path, owner_config: Path, out: Path,
              run_id: str, sample: bool = False, days: int = WINDOW_DAYS, limit: int = LIMIT) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    result: dict[str, Any] = {"run_id": run_id, "at": now.isoformat(timespec="seconds"), "sample": sample,
                              "dry_run": True, "steps": steps, "meetings": [], "out_dir": str(out)}
    step(steps, "n01", "ok", "手で起動（試運転）")
    step(steps, "n02", "not_run", "録音と依頼は人の手。試運転は控えから始める")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("shape")
    except (OSError, ValueError) as e:
        step(steps, "n03", "failed", f"scan の控えを読めない（{type(e).__name__}）。候補なしとは扱わない")
        result["status"] = "failed"
        return result
    if curate._disabled(state):
        step(steps, "n03", "not_run", "停止の指定あり")
        result["status"] = "disabled"
        return result
    shown, counts = pick(state, now, days, limit)
    result["scan"] = {**counts, "shown": len(shown), "last_scan_at": state.get("last_scan_at")}
    stale = str(state.get("last_scan_at") or "")[:10] < (now - timedelta(days=2)).date().isoformat()
    step(steps, "n03", "partial" if stale else "ok",
         f"控え {counts['proposals']} 件から {len(shown)} 件" + ("（控えが2日より古い）" if stale else ""))
    if sample:
        result["decisions"] = {"status": "not_read", "reason": "sample"}
    else:
        ids, err = read_decisions()
        result["decisions"] = ({"status": "read", "ids": ids, "applied": []} if ids is not None
                               else {"status": "unconfirmed", "error": err})

    previous = os.environ.get("JARVIS_MEETING_OWNER_CONFIG")
    os.environ["JARVIS_MEETING_OWNER_CONFIG"] = str(owner_config)
    try:
        result["owner_config"] = "present" if owner_config.is_file() else "missing"
        result["meetings"] = [build_meeting(p, prepared_dir, out, voice=not sample) for p in shown]
    finally:
        if previous is None:
            os.environ.pop("JARVIS_MEETING_OWNER_CONFIG", None)
        else:
            os.environ["JARVIS_MEETING_OWNER_CONFIG"] = previous

    ms = result["meetings"]
    ready = sum(m["status"] == "waiting_approval" for m in ms)
    waiting = sum(m["status"] == "waiting_curate" for m in ms)
    failed = sum(m["status"] == "failed" for m in ms)
    queued = sum(m.get("queued", 0) for m in ms)
    held = sum(m.get("held", 0) for m in ms)
    step(steps, "n04", "failed" if failed else "waiting" if waiting else "ok" if ready else "not_run",
         f"整理済み {ready} 件・整理待ち {waiting} 件・壊れ {failed} 件")
    step(steps, "n05", "waiting" if ready else "not_run", f"承認待ち {ready} 件（試運転は承認したことにしない）")
    step(steps, "n06", "ok" if ready else "not_run",
         f"予定を手元に出した（本番の書き込みなし）: 312 へ {queued} 件・保留 {held} 件")
    step(steps, "n07", "not_run", "312 の個別承認は呼ばない")
    result["status"] = ("failed" if failed else
                        "partial" if stale or waiting or result["owner_config"] == "missing" else "ok")
    return result


def format_summary(r: dict[str, Any]) -> str:
    lines = [f"714 試運転 {r['run_id']} 状態={r['status']}" + ("（架空の見本）" if r["sample"] else "")]
    lines += [f"  {s['node']} {s['status']}: {s['note']}" for s in r["steps"]]
    if "scan" in r:
        c = r["scan"]
        lines.append(f"  内訳: 保存済み {c['saved']}・家族会議 {c['family']}・古い/日付なし {c['old_or_no_date']}・上限で出さない {c['not_shown_by_limit']}")
    if r.get("owner_config") == "missing":
        lines.append("  注意: 本人の呼び名の設定が無いので、候補はすべて保留になる")
    if r.get("decisions", {}).get("status") == "unconfirmed":
        lines.append("  注意: 判断の記録は未確認（読めなかった。基準なしとは扱わない）")
    lines.append(f"  出力: {r['out_dir']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trial", help="通しの試運転（書き込み・送信なし）")
    t.add_argument("--sample", action="store_true", help="架空の見本で動かす")
    t.add_argument("--state", type=Path, help="scan の控え（meeting_minutes_curate.json）")
    t.add_argument("--prepared-dir", type=Path)
    t.add_argument("--owner-config", type=Path)
    t.add_argument("--days", type=int, default=WINDOW_DAYS)
    t.add_argument("--limit", type=int, default=LIMIT)
    t.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    t.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    s = sub.add_parser("status", help="直近の試運転の要約")
    s.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    args = ap.parse_args(argv)

    if args.cmd == "status":
        latest = args.state_dir / "latest.json"
        if not latest.is_file():
            print("714 試運転の記録はまだ無い")
            return 1
        print(format_summary(json.loads(latest.read_text(encoding="utf-8"))))
        return 0

    now = datetime.fromisoformat(args.now) if args.now else datetime.now(JST)
    now = now if now.tzinfo else now.replace(tzinfo=JST)
    run_id = now.strftime("%Y%m%d-%H%M%S") + ("-sample" if args.sample else "")
    out = args.state_dir / "runs" / run_id
    args.state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(args.state_dir, 0o700)
    with tempfile.TemporaryDirectory() as tmp:
        if args.sample:
            state_path, prepared_dir, owner = make_sample(Path(tmp), now)
        else:
            state_path = args.state or default_input(".jarvis_state/meeting_minutes_curate.json")
            prepared_dir = args.prepared_dir or default_input(".jarvis_state/meeting_minutes_prepared")
            owner = args.owner_config or Path(
                os.environ.get("JARVIS_MEETING_OWNER_CONFIG") or default_input("config/meeting_owner.private.json"))
        result = run_trial(now, state_path=state_path, prepared_dir=prepared_dir, owner_config=owner,
                           out=out, run_id=run_id, sample=args.sample, days=args.days, limit=args.limit)
    dump(out / "result.json", result)
    dump(args.state_dir / "latest.json", result)
    log = args.state_dir / "daily_log.jsonl"
    with os.fdopen(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": run_id, "status": result["status"], "steps": result["steps"]},
                           ensure_ascii=False) + "\n")
    print(format_summary(result))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())

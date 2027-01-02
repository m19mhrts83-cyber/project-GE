#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""714 議事録整理係 — 通しの試運転（dry-run 専用・読むだけ・AI を呼ばない）。

  cd ~/git-repos && set -a; source .env.jarvis_private; set +a
  python3 scripts/jarvis_minutes_714_trial.py trial            # 直近の scan の控えを読む
  python3 scripts/jarvis_minutes_714_trial.py trial --sample   # 架空の見本で n01〜n07 を通す
  python3 scripts/jarvis_minutes_714_trial.py status           # 直近の試運転の要約
  python3 scripts/jarvis_minutes_714_trial.py skip 2 4         # 直近の試運転の 2番・4番を見送り（二度と出さない）
  python3 scripts/jarvis_minutes_714_trial.py skip --id <会議ID> --reason "本人の言葉"
  python3 scripts/jarvis_minutes_714_trial.py unskip --id <会議ID>   # 見送りの取消
  python3 scripts/jarvis_minutes_714_trial.py skipped          # 見送りの一覧

守ること（試運転）:
  Genspark を呼ばない（714 の scan が残した控えを読む）。Notion へ書かない。312 の送り待ちの箱と
  本番の表へ書かない。Slack に送らない・削除しない・お金に触れない。--apply も --post も無い。
  Notion に作る予定のページと 312 へ渡す予定の候補は、手元のファイルに出すだけ。
  通信は読むだけの3つ（判断の記録・読み替え辞書・Notion の二重の確かめ）。--sample では通信しない。
  読めない時は「候補なし」「基準なし」と扱わず、失敗か未確認と出す。
記録: ~/.jarvis_state/714/（runs/<run_id>/ 一式・daily_log.jsonl・latest.json・skipped.json。
  会議の中身を含むので本人だけが読める権限 0700/0600）。
停止: JARVIS_MEETING_MINUTES_CURATE_DISABLE=1 か state の disabled（本線と同じ）。
工程番号は 714 の flow.json の n01〜n07 に合わせる。

決まったこと（2027-01-01 松野さん・flow.json の decisions Q1〜Q5）:
  Q1 本人の呼び名は非公開の config/meeting_owner.private.json（git 管理外）。
  Q2 整理（下ごしらえ）は頼まれた時だけ。定時は作らない（このスクリプトにも定時は無い）。
  Q3 置き場は了承の時に内容別の案を出す。案は承認用 md と Notion の予定 JSON に書くだけ（Notion へは書かない）。
     置き場の一覧は非公開の config/meeting_places.private.json（見本 config/meeting_places.example.json）。
     一覧が無い・語が当たらない・同点の時は電話・面談の _Inbox を案にする。一覧が壊れている時は案を出さない（未確認）。
     整理待ちの件は題と要約だけで仮の案を付ける（整理済み本文ができたら本文も入れて出し直す）。
  Q4 出す範囲は直近14日・点数順に5件。見送った会議は skipped.json に記録し、二度と出さない。
     見送りの記録が読めない時は失敗にする（見送りなしとは扱わない）。理由は本人が言った時だけ --reason で残す。
  Q5 朝の候補は知らせない（このスクリプトは Slack に送らない）。

二重保存の確かめ（2027-01-01・アイテム520）: 置き場の案を出す前に、同じ会議らしいページが Notion に
  既にないかを読むだけで探す（jarvis_minutes_714_dup.py）。当たれば「既にある恐れ・見送りの候補」と
  ページのリンクを出す。見送りは本人の指示があるまで記録しない。読めない置き場は番号で出し、
  その時は「無い」とせず未確認にする。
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
import jarvis_minutes_714_dup as dup714  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
# 本物の控えと非公開設定は Mac の本体 checkout にある（worktree から動かしても同じ物を読む）
MAIN = Path.home() / "git-repos"
DEFAULT_STATE_DIR = Path.home() / ".jarvis_state" / "714"
WINDOW_DAYS = 14  # 確定（Q4・2027-01-01）
LIMIT = 5         # 確定（Q4・2027-01-01）
SKIP_FILE = "skipped.json"
PLACES_NAME = "config/meeting_places.private.json"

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


def make_sample_places(root: Path) -> Path:
    """架空の置き場の一覧（実在の Notion ページは使わない）。"""
    places = root / "places.json"
    dump(places, {"version": 1, "places": [
        {"key": "sample-loan", "title": "架空の置き場（融資）", "page_id": "sample-page-loan", "terms": ["融資"]},
        {"key": "sample-repair", "title": "架空の置き場（修繕）", "page_id": "sample-page-repair", "terms": ["修繕"]},
        {"key": "sample-closed", "title": "架空の置き場（読めない）", "page_id": "sample-page-closed", "terms": []},
    ]})
    return places


def make_sample_reader(now: datetime) -> dup714.Reader:
    """架空の Notion（通信なし）。融資の置き場に同じ日付のページが1つ、1か所は読めない（404）。"""
    day = now.astimezone(JST).date()

    def read(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if "sample-page-closed" in path:
            raise dup714.Unreadable("http_404")
        if path.startswith("/blocks/sample-page-loan/"):
            return {"results": [{"type": "child_page", "id": "sample-existing-page",
                                 "created_time": f"{day.isoformat()}T00:00:00.000Z",
                                 "child_page": {"title": f"架空の定例 {day.year}年{day.month}月{day.day}日"}}]}
        if path.startswith("/blocks/sample-existing-page/"):
            return {"results": [{"type": "paragraph", "paragraph": {
                "rich_text": [{"plain_text": "架空の打ち合わせ（融資）の記録"}]}}]}
        return {"results": []}

    return read


def real_reader() -> dup714.Reader:
    """本物の Notion を読むだけの口。鍵が無ければ、読む時に未確認になる。"""
    token = (os.environ.get("NOTION_API_TOKEN") or curate.personal_value("NOTION_API_TOKEN") or "").strip()
    return dup714.notion_reader(token)


def prepared_name(meeting_id: str) -> str:
    return curate._prepared_path(meeting_id).name


def load_skips(path: Path) -> dict[str, Any]:
    """見送りの記録を読む。無ければ空。壊れていれば ValueError（見送りなしとは扱わない）。"""
    if not path.exists():
        return {"version": 1, "skipped": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("skipped"), dict):
        raise ValueError("skipped.json の形が違う")
    return data


def pick(state: dict[str, Any], now: datetime, days: int, limit: int,
         skipped: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """控えの候補から、今回人に見せる分を選ぶ（保存済み・見送り・家族会議・古い物を外し、点数→新しい順）。"""
    saved = state.get("saved") or {}
    skipped = skipped or {}
    since = (now - timedelta(days=days)).date().isoformat()
    counts = {"proposals": 0, "saved": 0, "skipped": 0, "family": 0, "old_or_no_date": 0, "not_shown_by_limit": 0}
    keep = []
    for p in state.get("proposals") or []:
        counts["proposals"] += 1
        if p.get("meeting_id") in saved:
            counts["saved"] += 1
        elif p.get("meeting_id") in skipped:
            counts["skipped"] += 1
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


def load_places(path: Path) -> tuple[list[dict[str, Any]], str]:
    """置き場の一覧（非公開）。戻り値の2つ目は present / missing / broken。"""
    if not path.is_file():
        return [], "missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        places = data["places"]
        if not isinstance(places, list):
            raise TypeError("places")
        for pl in places:
            if not (isinstance(pl, dict) and pl.get("key") and pl.get("page_id")
                    and isinstance(pl.get("terms") or [], list)):
                raise ValueError("place")
        return places, "present"
    except (OSError, ValueError, KeyError, TypeError):
        return [], "broken"


def inbox_place() -> dict[str, Any]:
    """電話・面談の _Inbox（config/notion_phone_meeting.yaml。読むだけ）。"""
    try:
        cfg = curate._load_yaml()
    except (OSError, ValueError, SystemExit):
        cfg = {}
    return {"key": "inbox", "title": str(cfg.get("inbox_title") or "_Inbox"),
            "page_id": str(cfg.get("inbox_page_id") or "")}


def propose_place(text: str, places: list[dict[str, Any]], places_status: str,
                  inbox: dict[str, Any]) -> dict[str, Any]:
    """内容別の置き場の案（Q3）。語の当たり数が一番多い1か所。0件・同点・一覧なしは _Inbox。壊れていれば案なし。"""
    if places_status == "broken":
        return {"status": "unconfirmed", "reason": "places_config_broken", "proposal": None, "choices": []}
    scored = []
    for pl in places:
        hits = sorted({t for t in (pl.get("terms") or []) if t and str(t) in text})
        scored.append((len(hits), pl, hits))
    scored.sort(key=lambda x: -x[0])
    choices = [{"key": pl["key"], "title": pl.get("title") or pl["key"], "page_id": pl["page_id"], "hits": len(h)}
               for n, pl, h in scored]
    choices.append({**inbox, "hits": 0})
    top = scored[0][0] if scored else 0
    if places_status == "missing":
        basis = "places_config_missing"
    elif top == 0:
        basis = "no_term_hit"
    elif len(scored) > 1 and scored[1][0] == top:
        basis = "tie"
    else:
        best = scored[0]
        return {"status": "proposed", "reason": "terms", "terms_hit": best[2],
                "proposal": choices[0], "choices": choices}
    return {"status": "proposed", "reason": basis, "proposal": choices[-1], "choices": choices}


def dup_note(dup: dict[str, Any]) -> str:
    """承認用 md の先頭に出す、二重の確かめの結果。"""
    if dup["status"] == "suspected":
        lines = ["## ⚠️ 既にある恐れ（見送りの候補・見送りは指示があるまで記録しない）", ""]
        lines += [f"- {'強' if h['level'] == 'strong' else '弱（人が確かめる）'}: [{h['title']}]({h['url']})"
                  f"（{'・'.join(h['reasons'])}）" for h in dup["hits"]]
    elif dup["status"] == "unconfirmed":
        lines = ["## 二重の確かめ: 未確認（読めない所がある。「無い」ではない）"]
    else:
        lines = ["## 二重の確かめ: 読める範囲に当たりなし"]
    return "\n".join(lines) + "\n\n"


def step(steps: list[dict[str, Any]], node: str, status: str, note: str) -> None:
    steps.append({"node": node, "status": status, "note": note})


def build_meeting(p: dict[str, Any], prepared_dir: Path, out: Path, *, voice: bool,
                  places: list[dict[str, Any]] | None = None, places_status: str = "missing",
                  inbox: dict[str, Any] | None = None, dup: dict[str, Any] | None = None,
                  number: int = 0, run_id: str = "", unreadable: set[str] | None = None) -> dict[str, Any]:
    """1会議ぶんの n04〜n06。整理済み本文が無ければ「整理待ち」で止める（置き場の案は題と要約だけで付ける）。"""
    inbox = inbox or {"key": "inbox", "title": "_Inbox", "page_id": ""}
    mid = str(p.get("meeting_id") or "")
    dup = dup or {"status": "unconfirmed", "hits": [], "gaps": ["not_checked"]}
    path = prepared_dir / prepared_name(mid)
    if not path.is_file():
        place = propose_place(f"{p.get('title', '')}\n{p.get('summary_preview', '')}",
                              places or [], places_status, inbox)
        return {"meeting_id": mid, "title": p.get("title"), "status": "waiting_curate", "duplicate": dup,
                "place": {"status": place["status"], "reason": place["reason"],
                          "key": (place["proposal"] or {}).get("key"), "basis": "title_summary"}}
    try:
        art = mt.prepared(mt.load_json(path), mid)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"meeting_id": mid, "title": p.get("title"), "status": "failed", "error": type(e).__name__}
    day = str(p.get("created") or "")[:10]
    body, recording, vfix = curate._voice_fix(art["body"], str(p.get("title") or ""), count=False, enabled=voice)
    try:
        title, children = curate.page_plan(body, mid, str(p.get("project_url") or ""), recording, day)
    except ValueError as e:
        return {"meeting_id": mid, "title": p.get("title"), "status": "failed", "error": str(e)}
    name = hashlib.sha256(mid.encode()).hexdigest()[:12]
    cands = art["candidates"]
    handoff = [c for c in cands if c["status"] == "queued"]
    held = [c for c in cands if c["status"] != "queued"]
    place = propose_place(f"{p.get('title', '')}\n{p.get('summary_preview', '')}\n{body}",
                          places or [], places_status, inbox)
    if place["proposal"]:
        lines = [f"案: {place['proposal']['title']}（{place['reason']}）", "選べる置き場:"]
        lines += [f"  {i}. {c['title']}" for i, c in enumerate(place["choices"], 1)]
    else:
        lines = ["案なし: 置き場の一覧を読めない（未確認。_Inbox とは決めない）。apply は --place を指定するまで書かない"]
    if place["proposal"] and place["proposal"]["key"] in (unreadable or set()):
        lines.append("⚠️ 案の置き場を今は読めない。apply は書かずに止まる（接続を直すか --place で選ぶ）")
    write_private(out / f"{name}_approval.md",
                  f"# Notion に残すか（承認待ち・未保存）\n\n{dup_note(dup)}{title}\n\n{body}\n\n"
                  f"本人の やる事の候補 {len(handoff)} 件／保留・他の人 {len(held)} 件\n\n"
                  "## 置き場（了承の時に選ぶ）\n\n" + "\n".join(lines) + "\n\n"
                  f"了承後: `apply --run {run_id} --select {number}`（別の置き場は `--place <key>`）\n")
    dump(out / f"{name}_notion.dryrun.json",
         {"written": False, "title": title, "duplicate": dup, "place": place, "children": children})
    dump(out / f"{name}_handoff312.dryrun.json", {
        "written": False, "condition": "Notion 保存の了承と保存成功の後だけ",
        "queued": handoff, "held_or_excluded": held})
    return {"meeting_id": mid, "title": title, "status": "waiting_approval", "blocks": len(children),
            "queued": len(handoff), "held": len(held),
            "held_reasons": sorted({c["owner_resolution"]["reason"] for c in held}),
            "place": {"status": place["status"], "reason": place["reason"],
                      "key": (place["proposal"] or {}).get("key")},
            "duplicate": dup, "voice_fix": vfix.get("status")}


def run_trial(now: datetime, *, state_path: Path, prepared_dir: Path, owner_config: Path, out: Path,
              run_id: str, sample: bool = False, days: int = WINDOW_DAYS, limit: int = LIMIT,
              skips_path: Path | None = None, places_path: Path | None = None,
              reader: dup714.Reader | None = None) -> dict[str, Any]:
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
    try:
        skipped = load_skips(skips_path)["skipped"] if skips_path else {}
    except (OSError, ValueError) as e:
        step(steps, "n03", "failed", f"見送りの記録を読めない（{type(e).__name__}）。見送りなしとは扱わない")
        result["status"] = "failed"
        return result
    shown, counts = pick(state, now, days, limit, skipped)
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
        places, places_status = load_places(places_path) if places_path else ([], "missing")
        result["places_config"] = places_status
        inbox = inbox_place()
        dups: list[dict[str, Any]] = []
        if shown:  # 置き場の案を出す前に、同じ会議のページが既にないかを読むだけで確かめる
            reader = reader or (make_sample_reader(now) if sample else real_reader())
            index = dup714.read_places(reader, places, inbox)
            result["places_read"] = {k: index[k] for k in ("total", "unreadable", "inbox_error")}
            cache: dict[str, str | None] = {}
            dups = [dup714.find_duplicates(reader, p, index, places_status=places_status, cache=cache)
                    for p in shown]
        result["meetings"] = [build_meeting(p, prepared_dir, out, voice=not sample, places=places,
                                            places_status=places_status, inbox=inbox, dup=d,
                                            number=n, run_id=run_id,
                                            unreadable={u["key"] for u in result.get("places_read", {}).get("unreadable", [])})
                              for n, (p, d) in enumerate(zip(shown, dups), 1)]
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
    suspected = sum(m.get("duplicate", {}).get("status") == "suspected" for m in ms)
    result["duplicates_suspected"] = suspected
    unchecked = any(m.get("duplicate", {}).get("gaps") for m in ms)
    result["status"] = ("failed" if failed else
                        "partial" if stale or waiting or unchecked or result["owner_config"] == "missing" else "ok")
    return result


def format_summary(r: dict[str, Any]) -> str:
    lines = [f"714 試運転 {r['run_id']} 状態={r['status']}" + ("（架空の見本）" if r["sample"] else "")]
    lines += [f"  {s['node']} {s['status']}: {s['note']}" for s in r["steps"]]
    if "scan" in r:
        c = r["scan"]
        lines.append(f"  内訳: 保存済み {c['saved']}・見送り {c.get('skipped', 0)}・家族会議 {c['family']}・"
                     f"古い/日付なし {c['old_or_no_date']}・上限で出さない {c['not_shown_by_limit']}")
    for i, m in enumerate(r.get("meetings") or [], 1):
        place = m.get("place")
        note = ""
        if place:
            early = "・題と要約だけの仮の案" if place.get("basis") == "title_summary" else ""
            note = f"（置き場の案 {place['key'] or 'なし'}{early}）"
        dup = m.get("duplicate") or {}
        if dup.get("status") == "suspected":
            top = dup["hits"][0]
            strength = "" if top["level"] == "strong" else "・弱い当たり"
            note = f"【既にある恐れ・見送りの候補{strength}】{top['url']} {note}"
        elif dup.get("status") == "unconfirmed":
            note += "【二重は未確認】"
        lines.append(f"  {i}. {m['status']}{note}")
    if "duplicates_suspected" in r:
        lines.append(f"  二重の恐れ: {r['duplicates_suspected']} 件（見送りは記録していない）")
    read = r.get("places_read")
    if read:
        nos = "・".join(str(u["no"]) for u in read["unreadable"])
        lines.append(f"  読めない置き場: {len(read['unreadable'])} か所" +
                     (f"（{nos}）／全 {read['total']} か所。そこでは二重の確かめが未確認（404 は「無い」ではない）"
                      if nos else f"／全 {read['total']} か所"))
        if read.get("inbox_error"):
            lines.append("  _Inbox も読めない（二重の確かめは未確認）")
    if r.get("owner_config") == "missing":
        lines.append("  注意: 本人の呼び名の設定が無いので、候補はすべて保留になる")
    if r.get("places_config") == "broken":
        lines.append("  注意: 置き場の一覧を読めない（置き場の案は出していない）")
    if r.get("decisions", {}).get("status") == "unconfirmed":
        lines.append("  注意: 判断の記録は未確認（読めなかった。基準なしとは扱わない）")
    lines.append(f"  出力: {r['out_dir']}")
    return "\n".join(lines)


def cmd_skips(args: argparse.Namespace) -> int:
    """見送りの記録（~/.jarvis_state/714/skipped.json・本人だけ読める）。Notion・本番の表へは書かない。"""
    path = args.state_dir / SKIP_FILE
    try:
        data = load_skips(path)
    except (OSError, ValueError) as e:
        print(f"見送りの記録を読めない（{type(e).__name__}）。直してからやり直す: {path}", file=sys.stderr)
        return 1
    skipped = data["skipped"]
    if args.cmd == "skipped":
        print(f"見送り {len(skipped)} 件")
        for mid, v in sorted(skipped.items(), key=lambda kv: str(kv[1].get("skipped_at") or "")):
            print(f"  {v.get('skipped_at', '')[:10]} {mid} {v.get('title') or ''}")
        return 0
    if args.cmd == "unskip":
        gone = [mid for mid in args.ids if skipped.pop(mid, None) is not None]
        missing = [mid for mid in args.ids if mid not in gone]
        if gone:
            dump(path, data)
        print(f"見送りを取り消した {len(gone)} 件" + (f"・記録に無い {len(missing)} 件" if missing else ""))
        return 0 if not missing else 2
    if not args.numbers and not args.ids:
        print("番号か --id を指定する", file=sys.stderr)
        return 2
    targets: list[tuple[str, str, str | None]] = [(mid, "", None) for mid in args.ids]
    if args.numbers:
        latest = args.state_dir / "latest.json"
        try:
            last = json.loads(latest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print("直近の試運転の記録を読めない。--id で指定する", file=sys.stderr)
            return 2
        ms = last.get("meetings") or []
        for n in args.numbers:
            if not 1 <= n <= len(ms):
                print(f"番号が範囲外: {n}（1〜{len(ms)}）", file=sys.stderr)
                return 2
            targets.append((str(ms[n - 1]["meeting_id"]), str(ms[n - 1].get("title") or ""), last.get("run_id")))
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(JST)
    now = now if now.tzinfo else now.replace(tzinfo=JST)
    added = 0
    for mid, title, run_id in targets:
        if not mid or mid in skipped:
            continue
        rec: dict[str, Any] = {"skipped_at": now.isoformat(timespec="seconds"), "by": "本人の指示",
                               "scope": "恒久（二度と出さない・unskip で取消）"}
        if title:
            rec["title"] = title
        if run_id:
            rec["run_id"] = run_id
        if args.reason:
            rec["reason"] = args.reason
        skipped[mid] = rec
        added += 1
    args.state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(args.state_dir, 0o700)
    dump(path, data)
    print(f"見送りを記録した {added} 件（合計 {len(skipped)} 件）: {path}")
    return 0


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
    t.add_argument("--places", type=Path, help="置き場の一覧（無ければ config/meeting_places.private.json）")
    s = sub.add_parser("status", help="直近の試運転の要約")
    s.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    k = sub.add_parser("skip", help="見送りを記録する（二度と出さない）")
    k.add_argument("numbers", nargs="*", type=int, help="直近の試運転の番号（status に出る 1〜）")
    k.add_argument("--id", action="append", default=[], dest="ids", help="会議 ID（何回でも）")
    k.add_argument("--reason", default="", help="本人が言った理由（言っていなければ付けない）")
    k.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    k.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    u = sub.add_parser("unskip", help="見送りを取り消す")
    u.add_argument("--id", action="append", required=True, dest="ids")
    u.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    ls = sub.add_parser("skipped", help="見送りの一覧")
    ls.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    args = ap.parse_args(argv)

    if args.cmd in ("skip", "unskip", "skipped"):
        return cmd_skips(args)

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
    (args.state_dir / "runs").mkdir(parents=True, exist_ok=True)
    os.chmod(args.state_dir, 0o700)
    os.chmod(args.state_dir / "runs", 0o700)
    with tempfile.TemporaryDirectory() as tmp:
        skips = args.state_dir / SKIP_FILE
        if args.sample:
            state_path, prepared_dir, owner = make_sample(Path(tmp), now)
            places = make_sample_places(Path(tmp))
            skips = Path(tmp) / SKIP_FILE  # 見本は本物の見送りを読まない
        else:
            state_path = args.state or default_input(".jarvis_state/meeting_minutes_curate.json")
            prepared_dir = args.prepared_dir or default_input(".jarvis_state/meeting_minutes_prepared")
            owner = args.owner_config or Path(
                os.environ.get("JARVIS_MEETING_OWNER_CONFIG") or default_input("config/meeting_owner.private.json"))
            places = args.places or default_input(PLACES_NAME)
        result = run_trial(now, state_path=state_path, prepared_dir=prepared_dir, owner_config=owner,
                           out=out, run_id=run_id, sample=args.sample, days=args.days, limit=args.limit,
                           skips_path=skips, places_path=places)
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

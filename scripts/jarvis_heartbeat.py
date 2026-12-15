#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定時の心拍の書き込み口（アイテム419）— 各室の定時が「見た件数と結果」を1行で残す。AI を呼ばない。

  python3 ~/git-repos/scripts/jarvis_heartbeat.py --job launchd:jarvis.partner-111-night --result ok --seen 12
  python3 ~/git-repos/scripts/jarvis_heartbeat.py --job orca:0f8deec4 --result zero --seen 0 --note "対象なし"

  --job    名簿の定時ID（/schedule-watch の画面に出ている物をそのまま）
  --result ok（見て異常なし）/ zero（見たが対象0件）/ alert（見て異常を見つけた）/ error（途中で失敗）
  --seen   見た件数（分からなければ付けない）
  --note   短い理由（80字まで。取引先名・物件名・金額・本文は書かない）

約束:
  - 呼び出し元の定時を止めない。何があっても終了コードは 0（失敗は標準エラーに1行）。
  - 書く先は Supabase の schedule_heartbeats（source=writer・その日の行に足し込む）。
  - 届かなければ .jarvis_state/schedule_watch/heartbeat_spool.jsonl に残し、Mac の収集が取り込む。
  - 書かなくても「走った・失敗した・止まった」は収集が外から集める。書くと見た件数と🟡の判定が正確になる。
環境: JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（無ければ .env.jarvis_private から読む。値は出さない）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
TABLE = "schedule_heartbeats"
RESULTS = ("ok", "zero", "alert", "error")
JOB_RE = re.compile(r"^(orca|gha|launchd|ext):[\w.\-]{1,150}$")
# 差し替え: 控えの置き場（Mac の本線の checkout を優先）
SPOOL_REL = Path(".jarvis_state") / "schedule_watch" / "heartbeat_spool.jsonl"


def spool_path() -> Path:
    main = Path.home() / "git-repos"
    return (main if (main / ".jarvis_state").is_dir() else REPO) / SPOOL_REL


def load_env() -> None:
    """JARVIS_SUPABASE_* だけを .env.jarvis_private から読む（既にある env は上書きしない・値は出さない）。"""
    for f in (Path.home() / "git-repos" / ".env.jarvis_private", REPO / ".env.jarvis_private"):
        if not f.is_file():
            continue
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.replace("export ", "").strip()
            if k.startswith("JARVIS_SUPABASE_") and k not in os.environ:
                os.environ[k] = v.strip().strip('"').strip("'")
        return


def rest(method: str, path: str, body: Any = None, *, prefer: str = "", timeout: int = 20) -> Any:
    """PostgREST を呼ぶ。env が無ければ RuntimeError。"""
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise RuntimeError("JARVIS_SUPABASE_* 未設定")
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if prefer:
        headers["Prefer"] = prefer
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{url}/rest/v1/{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        # 本文に秘密は無いが、長い応答をログへ流さない
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:160]}") from None
    return json.loads(raw) if raw.strip() else None


def upsert_rows(rows: list[dict[str, Any]]) -> None:
    for i in range(0, len(rows), 200):
        rest("POST", f"{TABLE}?on_conflict=job_id,day,source", rows[i:i + 200],
             prefer="resolution=merge-duplicates,return=minimal")


def merge_beat(prev: dict[str, Any] | None, beat: dict[str, Any]) -> dict[str, Any]:
    """その日の writer の行に1回分を足し込む（純関数）。"""
    p = prev or {}
    seen = beat.get("seen")
    if seen is None:
        total = p.get("seen")
    else:
        total = int(p.get("seen") or 0) + int(seen)
    bad = beat["result"] in ("alert", "error")
    return {
        "job_id": beat["job_id"],
        "day": beat["day"],
        "source": "writer",
        "runs": int(p.get("runs") or 0) + 1,
        "fails": int(p.get("fails") or 0) + (1 if bad else 0),
        "seen": total,
        "last_run_at": beat["at"],
        "last_result": beat["result"],
        "note": beat.get("note"),
        "updated_at": beat["at"],
    }


def make_beat(job: str, result: str, seen: int | None, note: str | None, now: datetime) -> dict[str, Any]:
    if not JOB_RE.match(job):
        raise ValueError("--job は orca:… / gha:… / launchd:… / ext:… の形")
    if result not in RESULTS:
        raise ValueError(f"--result は {' / '.join(RESULTS)}")
    if seen is not None and seen < 0:
        raise ValueError("--seen は 0 以上")
    return {
        "job_id": job,
        "day": now.astimezone(JST).date().isoformat(),
        "at": now.astimezone(JST).isoformat(timespec="seconds"),
        "result": result,
        "seen": seen,
        "note": (note or "").strip()[:80] or None,
    }


def write_beat(beat: dict[str, Any]) -> None:
    q = f"{TABLE}?select=runs,fails,seen&job_id=eq.{urllib.parse.quote(beat['job_id'])}&day=eq.{beat['day']}&source=eq.writer"
    prev = rest("GET", q) or []
    upsert_rows([merge_beat(prev[0] if prev else None, beat)])


def spool(beat: dict[str, Any]) -> None:
    p = spool_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(beat, ensure_ascii=False) + "\n")


ENV_JOB = "JARVIS_HEARTBEAT_JOB"


def beat_if_scheduled(job: str, result: str, seen: int | None = None, note: str | None = None) -> bool:
    """定時の本体から呼ぶ。runner が env JARVIS_HEARTBEAT_JOB=<job> を置いた時だけ書く。

    手で動かした時・別の定時から子として呼ばれた時（env の job が違う）は書かない。
    例外は外へ出さず、ログに1行だけ残す（本体の終了コード・投稿は変えない）。戻り値は書きに行ったか。
    """
    try:
        if (os.environ.get(ENV_JOB) or "").strip() != job:
            return False
        argv = ["--job", job, "--result", result]
        if seen is not None:
            argv += ["--seen", str(int(seen))]
        if note:
            argv += ["--note", note]
        main(argv)
        return True
    except Exception as e:  # noqa: BLE001 — 本体を止めない
        print(f"heartbeat: 書けなかった（{type(e).__name__}）", file=sys.stderr)
        return False


def main(argv: list[str] | None = None) -> int:
    try:
        ap = argparse.ArgumentParser(description="定時の心拍を1行残す（必ず終了コード0）")
        ap.add_argument("--job", required=True)
        ap.add_argument("--result", required=True)
        ap.add_argument("--seen", type=int)
        ap.add_argument("--note")
        ap.add_argument("--dry-run", action="store_true")
        args = ap.parse_args(argv)
        beat = make_beat(args.job, args.result, args.seen, args.note, datetime.now(JST))
    except SystemExit:
        return 0  # 引数の誤りでも呼び出し元を止めない（argparse が理由を出す）
    except ValueError as e:
        print(f"heartbeat: 書かなかった（{e}）", file=sys.stderr)
        return 0
    if args.dry_run:
        print(json.dumps(beat, ensure_ascii=False))
        return 0
    try:
        load_env()
        write_beat(beat)
    except Exception as e:  # 届かない時は控えに残す
        try:
            spool(beat)
            print(f"heartbeat: 表に届かず控えに残した（{type(e).__name__}）", file=sys.stderr)
        except Exception as e2:
            print(f"heartbeat: 残せなかった（{type(e2).__name__}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

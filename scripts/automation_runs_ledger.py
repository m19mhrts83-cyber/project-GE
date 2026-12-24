#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orca の自動実行の回数台帳（AI なし・プログラムだけ）。2026-12-13 松野さん決定「作る（12月分から）」。

`orca automations runs` は自動実行ごとに直近 100 回しか残さない（5 分おきの物は約 8 時間分）。
月末に 1 か月の実数（見送り／AI が動いた）を出すため、こまめに集めて追記だけの台帳に残す。
Orca 1.4.322 からは、その 100 回のうち見送りは新しい 10 回しか残らない（5 分おきの物は約 50 分）。
毎時の collect では取りこぼすので、report は runNumber の抜けを見送りとして数え足す（inferred）。

  collect: 全自動実行の run を読み、まだ無い run_id だけを
           ~/.jarvis_state/automation_runs/runs.jsonl に 1 行ずつ足す。
           事前チェックとして使うので、既定の終了コードは 1（AI の回を起こさない）。--exit0 で 0。
  report --month 2026-12 [--json]: 日本時間でその月の合計と自動実行ごとの内訳。
           見送りの数は、番号の抜けから数え足した分（inferred）を含む。

事前チェックに設定する 1 行（定時の設定はこのスクリプトでは作らない）:
  /usr/bin/python3 ~/git-repos/scripts/automation_runs_ledger.py collect

記録する項目: run_id, automation_id, name, runNumber, scheduledFor, createdAt, status, trigger。
precheckResult の stdout・出力本文・エラー文は記録しない。秘密は扱わない。
orca の場所: 環境変数 ORCA_CLI_COMMAND → PATH の orca → Orca.app の中の CLI。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
LEDGER = Path.home() / ".jarvis_state" / "automation_runs" / "runs.jsonl"
APP_CLI = Path("/Applications/Orca.app/Contents/Resources/bin/orca")
FIELDS = ("run_id", "automation_id", "name", "runNumber", "scheduledFor", "createdAt", "status", "trigger")
SKIPPED = "skipped_precheck"
COMPLETED = "completed"


def find_orca(env: dict | None = None, which=shutil.which, app_cli: Path = APP_CLI) -> str:
    env = os.environ if env is None else env
    named = (env.get("ORCA_CLI_COMMAND") or "").strip()
    if named:
        return named
    found = which("orca", path=env.get("PATH"))
    if found:
        return found
    if app_cli.exists():
        return str(app_cli)
    raise SystemExit("orca コマンドが見つかりません（ORCA_CLI_COMMAND・PATH・Orca.app を見ました）")


def orca_json(orca: str, *args: str) -> dict:
    res = subprocess.run([orca, *args, "--json"], capture_output=True, text=True, timeout=120)
    if res.returncode != 0:
        raise RuntimeError(f"orca {' '.join(args[:2])} が失敗（終了コード {res.returncode}）")
    data = json.loads(res.stdout)
    if not data.get("ok", True):
        raise RuntimeError(f"orca {' '.join(args[:2])} が ok=false")
    return data.get("result") or {}


def to_row(run: dict, names: dict[str, str]) -> dict:
    aid = run.get("automationId") or ""
    return {
        "run_id": run.get("id"),
        "automation_id": aid,
        "name": names.get(aid, ""),
        "runNumber": run.get("runNumber"),
        "scheduledFor": run.get("scheduledFor"),
        "createdAt": run.get("createdAt"),
        "status": run.get("status"),
        "trigger": run.get("trigger"),
    }


def read_ledger(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # 書きかけの行は飛ばす（次の collect で同じ run が入り直す）
    return rows


def append_new(path: Path, rows: list[dict]) -> list[dict]:
    """まだ台帳に無い run_id だけを足し、足した行を返す。"""
    known = {r.get("run_id") for r in read_ledger(path)}
    new = []
    for r in rows:
        if r.get("run_id") and r["run_id"] not in known:
            known.add(r["run_id"])
            new.append(r)
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        new.sort(key=lambda r: (r.get("createdAt") or 0, r["run_id"]))
        with path.open("a", encoding="utf-8") as f:
            for r in new:
                f.write(json.dumps({k: r.get(k) for k in FIELDS}, ensure_ascii=False) + "\n")
    return new


def fetch_rows(orca: str) -> tuple[list[dict], list[str]]:
    autos = orca_json(orca, "automations", "list").get("automations") or []
    names = {a["id"]: a.get("name", "") for a in autos if a.get("id")}
    errors: list[str] = []

    def one(aid: str) -> list[dict]:
        try:
            return orca_json(orca, "automations", "runs", "--id", aid).get("runs") or []
        except Exception as e:  # 1 本読めなくても他は記録する
            errors.append(f"{names.get(aid, aid)}: {e}")
            return []

    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = [r for chunk in pool.map(one, list(names)) for r in chunk]
    return [to_row(r, names) for r in runs], errors


def cmd_collect(args) -> int:
    code = 0 if args.exit0 else 1
    try:
        rows, errors = fetch_rows(find_orca())
    except (Exception, SystemExit) as e:
        print(f"automation_runs_ledger: 読めませんでした（{e}）。台帳は変えていません。")
        return code
    new = append_new(Path(args.ledger), rows)
    st = Counter(r.get("status") for r in new)
    line = (f"automation_runs_ledger: 新しく{len(new)}件（見送り {st[SKIPPED]}・完了 {st[COMPLETED]}"
            f"・その他 {len(new) - st[SKIPPED] - st[COMPLETED]}）")
    if errors:
        line += f"／読めない自動実行 {len(errors)} 本"
    print(line)
    return code


def month_range_ms(month: str) -> tuple[int, int]:
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=JST)
    end = (start + timedelta(days=32)).replace(day=1)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def inferred_skips(rows: list[dict]) -> list[dict]:
    """runNumber の抜けを、見送りの回として補った行。

    番号は自動実行ごとに 1 ずつ増える。先に消えるのは見送りだけ（見送り以外は約 90 回分残る）なので、
    抜けは見送りとみなす。時刻は前後の回の間に等分に置く（月の境目の振り分け用）。
    """
    by: dict[str, dict[int, dict]] = defaultdict(dict)
    for r in rows:
        t = r.get("scheduledFor") or r.get("createdAt")
        if isinstance(r.get("runNumber"), int) and isinstance(t, (int, float)):
            by[r.get("automation_id") or ""][r["runNumber"]] = {"t": t, "name": r.get("name")}
    out = []
    for aid, nums in by.items():
        order = sorted(nums)
        for a, b in zip(order, order[1:]):
            ta, tb = nums[a]["t"], nums[b]["t"]
            for n in range(a + 1, b):
                out.append({"automation_id": aid, "name": nums[a]["name"], "runNumber": n, "status": SKIPPED,
                            "scheduledFor": ta + (tb - ta) * (n - a) / (b - a), "inferred": True})
    return out


def build_report(rows: list[dict], month: str) -> dict:
    lo, hi = month_range_ms(month)
    tot: Counter = Counter()
    per: dict[str, Counter] = defaultdict(Counter)
    names: dict[str, str] = {}
    for r in [*rows, *inferred_skips(rows)]:
        t = r.get("scheduledFor") or r.get("createdAt")
        if not isinstance(t, (int, float)) or not lo <= t < hi:
            continue
        kind = r.get("status") if r.get("status") in (SKIPPED, COMPLETED) else "other"
        aid = r.get("automation_id") or ""
        if r.get("name"):
            names[aid] = r["name"]
        for c in (tot, per[aid]):
            c["total"] += 1
            c[kind] += 1
            c["inferred"] += bool(r.get("inferred"))

    def pack(c: Counter) -> dict:
        return {"total": c["total"], SKIPPED: c[SKIPPED], COMPLETED: c[COMPLETED], "other": c["other"],
                "inferred": c["inferred"]}

    by = [{"automation_id": aid, "name": names.get(aid, ""), **pack(c)} for aid, c in per.items()]
    by.sort(key=lambda x: (-x["total"], x["name"]))
    return {"month": month, "timezone": "Asia/Tokyo", **pack(tot), "by_automation": by}


def cmd_report(args) -> int:
    rep = build_report(read_ledger(Path(args.ledger)), args.month)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    print(f"{rep['month']}（日本時間）: 全{rep['total']}回／見送り {rep[SKIPPED]}／完了 {rep[COMPLETED]}"
          f"／その他 {rep['other']}"
          + (f"（見送りのうち {rep['inferred']} 回は番号の抜けから数えた分）" if rep["inferred"] else ""))
    for x in rep["by_automation"]:
        print(f"  {x['total']:>5}  見送り{x[SKIPPED]:>5}  完了{x[COMPLETED]:>4}  その他{x['other']:>3}  {x['name'] or x['automation_id']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ledger", default=str(LEDGER), help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="新しい run を台帳に足す（既定の終了コード 1）")
    c.add_argument("--exit0", action="store_true", help="終了コードを 0 にする")
    r = sub.add_parser("report", help="月の合計と内訳")
    r.add_argument("--month", default=datetime.now(JST).strftime("%Y-%m"))
    r.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    return cmd_collect(args) if args.cmd == "collect" else cmd_report(args)


if __name__ == "__main__":
    sys.exit(main())

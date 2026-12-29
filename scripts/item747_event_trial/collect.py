#!/usr/bin/env python3
"""アイテム747: 影のイベント受信の時刻を Orca の実行記録から写し、物差しを出す。AI も Slack 送信も使わない。

  collect.py                     実行記録を写して、件数と中央値を出す
  collect.py --check-missed       2スレッドの投稿と突き合わせる（ボットの会話から実行する）

本文は保存しない。記録先は非公開の ~/.jarvis_reports/item747/trial_events.jsonl。
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

AUTOMATION_ID = "8010c3a7-3db2-452b-b614-ca9a7e516ec5"
THREADS = [
    "slack:T0C80H2UJ2J:C0CA3M5SNNS:1798498730.145359",
    "slack:T0C80H2UJ2J:C0CU8HVNA2X:1798501586.330789",
]
SENDER_MARKS = ("m19m.hrts83-dot", "松野")
READ_LIMIT = 100
OUT = Path.home() / ".jarvis_reports" / "item747" / "trial_events.jsonl"
ORCA = os.environ.get("ORCA_CLI_COMMAND", "orca")


def orca_json(*args):
    r = subprocess.run([ORCA, *args, "--json"], capture_output=True, text=True, timeout=120)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        d = {}
    if r.returncode != 0 or not d.get("ok"):
        raise RuntimeError(f"orca {' '.join(args[:2])} が失敗: {d.get('error') or r.stderr.strip()[:200]}")
    return d["result"]


def to_record(run):
    """実行記録1件 → 時刻だけの行。イベント起動でないものは None。"""
    ev = run.get("event")
    if run.get("trigger") != "event" or not ev:
        return None
    posted = ev.get("occurredAt")
    return {
        "run_id": run["id"],
        "status": run.get("status"),
        "trigger_id": ev.get("triggerId"),
        "event_key": ev.get("key"),
        "posted_ms": int(posted) if posted else None,
        "received_ms": run.get("createdAt"),
        "started_ms": run.get("dispatchedAt"),
    }


def merge(path, records):
    """run_id をキーに追記・更新する。Orca 側の履歴が消えても過去の行は残る。"""
    rows = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[row["run_id"]] = row
    for rec in records:
        rows[rec["run_id"]] = rec
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows.values()), encoding="utf-8")
    tmp.replace(path)
    return list(rows.values())


def median_sec(rows, start, end):
    values = [(r[end] - r[start]) / 1000 for r in rows if r.get(start) and r.get(end)]
    return round(statistics.median(values), 1) if values else None


def summary(rows):
    return {
        "events": len(rows),
        "not_started": sum(1 for r in rows if not r.get("started_ms")),
        "received_to_started_median_sec": median_sec(rows, "received_ms", "started_ms"),
        "posted_to_received_median_sec": median_sec(rows, "posted_ms", "received_ms"),
        "posted_to_started_median_sec": median_sec(rows, "posted_ms", "started_ms"),
    }


def message_ms(ref):
    return round(float(ref.rsplit(":", 1)[1]) * 1000)


def missed(messages, rows, since_ms):
    """対象の送り主の返信のうち、受信記録が無いものの ref を返す（±2秒で照合）。"""
    seen = [r["posted_ms"] for r in rows if r.get("posted_ms")]
    out = []
    for m in messages:
        who = f"{m.get('label') or ''} {m.get('author') or ''}"
        if not any(mark in who for mark in SENDER_MARKS):
            continue
        at = message_ms(m["ref"])
        if at < since_ms or any(abs(at - s) <= 2000 for s in seen):
            continue
        out.append(m["ref"])
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check-missed", action="store_true")
    args = p.parse_args(argv)

    automation = orca_json("automations", "show", AUTOMATION_ID)
    automation = automation.get("automation", automation)
    runs = orca_json("automations", "runs", "--id", AUTOMATION_ID)["runs"]
    rows = merge(OUT, [r for r in map(to_record, runs) if r])
    result = summary(rows)
    result["enabled"] = automation.get("enabled")

    if args.check_missed:
        lost, unknown = [], []
        for thread in THREADS:
            try:
                messages = orca_json("slack", "read", thread, "--limit", str(READ_LIMIT))["messages"]
            except (RuntimeError, KeyError) as e:
                unknown.append(f"{thread}: 読めない（{e}）")
                continue
            if len(messages) >= READ_LIMIT:
                unknown.append(f"{thread}: {READ_LIMIT}件の上限に達した")
            lost += missed(messages, rows, automation["createdAt"])
        result["missed"] = lost
        result["missed_unverified"] = unknown

    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 1 if result.get("missed_unverified") else 0


if __name__ == "__main__":
    sys.exit(main())

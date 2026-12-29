#!/usr/bin/env python3
"""アイテム745: GitHub Actions の集計と、今の「AIナビ登録人数の毎日報告」の数を照らす（Mac 用・AI なし・送信なし）。

GHA の artifact を gh で取って Mac の鍵で開き、旧の報告は `orca automations runs` の本文から数を読む。
どちらも ~/.jarvis_state/item745/ に控え（履歴が消えても残る）、結果は ~/.jarvis_reports/item745/shadow/ に出す。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
REPO = "m19mhrts83-cyber/project-GE"
WORKFLOW = "item745-registration-shadow.yml"
AUTOMATION = "9398b3bc-518b-437f-a4f5-9daaa640277f"
STATE = Path.home() / ".jarvis_state" / "item745"
REPORT = Path.home() / ".jarvis_reports" / "item745" / "shadow"

LABELS = {"total": "全体", "active": "有効", "pending": "承認待ち", "stopped": "停止中", "auto_total": "自動承認の累計", "mode": "モード",
          "diff_total": "前日比（全体）", "diff_active": "前日比（有効）", "diff_pending": "前日比（承認待ち）"}
REQUIRED = ("total", "active", "pending", "auto_total")


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def parse_old(text: str) -> dict:
    """旧の報告（AI が書く文）から数を読む。読めない項目は入れない（0 にしない）。"""
    t = text.replace("*", "")
    out: dict = {}

    def pick(key: str, *patterns: str) -> None:
        for p in patterns:
            m = re.search(p, t)
            if m:
                v = m.group(1).replace("±", "").replace("−", "-")
                out[key] = v if key == "mode" else int(v)
                return

    pick("total", r"全体\s*(\d+)\s*人", r"(\d+)\s*人（有効")
    pick("active", r"有効\s*(\d+)")
    pick("pending", r"承認待ち\s*(\d+)")
    pick("stopped", r"停止(?:中)?\s*(\d+)")
    pick("auto_total", r"累計\s*(\d+)\s*人", r"合計は\s*(\d+)\s*人")
    pick("mode", r"(?:設定|モード)は\s*(on|off|dry-run)")
    diff = re.search(r"前日比[はも]?\s*([^\n。]+)", t)
    if diff:
        for key, label in (("diff_total", "全体"), ("diff_active", "有効"), ("diff_pending", "承認待ち")):
            m = re.search(label + r"\s*([±+\-−]?\d+)", diff.group(1))
            if m:
                out[key] = int(m.group(1).replace("±", "").replace("−", "-"))
    return out


def shadow_numbers(snap: dict, day: str, cutoff: datetime) -> tuple[dict, datetime | None]:
    """旧の報告の時点（cutoff）に合わせた新の数と、今日の行が最後に書き換わった時刻。"""
    rows = {r["day"]: r for r in snap.get("days", [])}
    out: dict = {
        "auto_total": sum(1 for a in snap.get("sheet_approvals", []) if ts(a["created_at"]) <= cutoff),
        "mode": snap.get("mode"),
    }
    row = rows.get(day)
    if not row:
        return out, None
    out.update({k: row[k] for k in ("total", "active", "pending", "stopped")})
    prev = rows.get((datetime.fromisoformat(day) - timedelta(days=1)).date().isoformat())
    if prev:
        out.update({f"diff_{k}": row[k] - prev[k] for k in ("total", "active", "pending")})
    return out, ts(row["recorded_at"])


def judge(old: dict | None, snap: dict | None, day: str) -> dict:
    if not old or not snap:
        return {"day": day, "verdict": "欠測", "note": "旧の報告がありません" if not old else "GHA の集計がありません"}
    cutoff = ts(old["at"])
    new, recorded = shadow_numbers(snap, day, cutoff)
    o = old["numbers"]
    diffs = [k for k in o if k in new and new[k] != o[k]]
    unread = [LABELS[k] for k in REQUIRED if k not in o or k not in new]
    # 今日の行は取り込みのたびに上書きされる。旧の報告より後に書き換わっていたら、人数の違いは判定しない
    # GHA が旧の報告より先に読んだ時も、その間の書き換えは見えないので同じ扱い
    late = recorded is not None and (recorded > cutoff or ts(snap["as_of"]) < cutoff)
    time_bound = {"total", "active", "pending", "stopped", "diff_total", "diff_active", "diff_pending"}
    real = [k for k in diffs if not (late and k in time_bound)]
    detail = "・".join(f"{LABELS[k]} 旧{o[k]}→新{new[k]}" for k in diffs)
    if real:
        verdict = "不一致"
    elif diffs:
        verdict = "保留（時刻ずれ）"
    elif unread:
        verdict, detail = "読めず", "比べられない項目: " + "・".join(unread)
    else:
        verdict = "一致"
    return {"day": day, "verdict": verdict, "note": detail}


def run(cmd: list[str]) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120).stdout


def save(kind: str, day: str, data: dict) -> None:
    d = STATE / kind
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{day}.json"
    if not p.exists():  # その日の最初の1回を残す
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        p.chmod(0o600)


def load(kind: str) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((STATE / kind).glob("*.json"))}


def collect_old() -> None:
    runs = json.loads(run(["orca", "automations", "runs", "--id", AUTOMATION, "--limit", "100", "--json"]))["result"]["runs"]
    for r in sorted(runs, key=lambda x: x["scheduledFor"]):
        snap = r.get("outputSnapshot") or {}
        if r.get("status") != "completed" or not snap.get("content"):
            continue
        day = datetime.fromtimestamp(r["scheduledFor"] / 1000, JST).date().isoformat()
        at = datetime.fromtimestamp(snap["capturedAt"] / 1000, JST).isoformat()
        save("old", day, {"at": at, "numbers": parse_old(snap["content"])})


def collect_new() -> None:
    rows = json.loads(run(["gh", "run", "list", "-R", REPO, "-w", WORKFLOW, "-L", "60", "--json", "databaseId,conclusion,event"]))
    have = load("shadow")
    seen = {s.get("run_id") for s in have.values()}
    for r in sorted(rows, key=lambda x: x["databaseId"]):
        if r["conclusion"] != "success" or r["event"] == "pull_request" or r["databaseId"] in seen:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            got = subprocess.run(["gh", "run", "download", str(r["databaseId"]), "-R", REPO, "-n", "item745-shadow", "-D", tmp],
                                 capture_output=True, text=True, timeout=120)
            if got.returncode != 0:
                continue  # skip した回・期限切れは artifact が無い
            plain = run(["openssl", "smime", "-decrypt", "-inform", "DER", "-binary",
                         "-in", str(Path(tmp) / "shadow.p7m"), "-inkey", str(STATE / "shadow_private.pem")])
        snap = json.loads(plain)
        snap["run_id"] = r["databaseId"]
        save("shadow", ts(snap["as_of"]).astimezone(JST).date().isoformat(), snap)


def render(results: list[dict]) -> str:
    n = {v: sum(1 for r in results if r["verdict"] == v) for v in ("一致", "不一致", "保留（時刻ずれ）", "読めず", "欠測")}
    lines = ["# 登録人数の並行照合（アイテム745）", "", "・".join(f"{k} {v}日" for k, v in n.items()), "",
             "|日付|判定|内容|", "|---|---|---|"]
    lines += [f"|{r['day']}|{r['verdict']}|{r['note']}|" for r in results]
    return "\n".join(lines) + "\n"


def main() -> int:
    errors = []
    for name, fn in (("旧の報告", collect_old), ("GHA の集計", collect_new)):
        try:
            fn()
        except Exception as e:  # 読めなかったことは 0 件と分けて出す
            errors.append(f"{name}を読めませんでした（{type(e).__name__}）")
    old, new = load("old"), load("shadow")
    # 照合は GHA の初回の日から
    days = sorted(d for d in set(old) | set(new) if new and d >= min(new))
    results = [judge(old.get(d), new.get(d), d) for d in days]
    REPORT.mkdir(parents=True, exist_ok=True)
    out = REPORT / "compare.md"
    out.write_text(render(results), encoding="utf-8")
    for e in errors:
        print(e, file=sys.stderr)
    print(out.read_text(encoding="utf-8") if results else "照合できる日がまだありません")
    print(out)
    return 1 if errors or any(r["verdict"] == "不一致" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())

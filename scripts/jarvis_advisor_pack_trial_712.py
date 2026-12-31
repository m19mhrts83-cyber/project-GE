#!/usr/bin/env python3
"""712 アドバイザー週次パック係の試運転（常に dry-run。AI は呼ばない）。

python3 scripts/jarvis_advisor_pack_trial_712.py --sample --end 2030-01-11
python3 scripts/jarvis_advisor_pack_trial_712.py --input-dir /path/to/dir --end 2030-01-11

材料を集める → 論点を整理 → 報告の下書きを 712 の output/<run_id>/ へ。
送信・投稿・削除・お金の操作・DB・Drive への書き込みの口は持たない。
Slack は「投稿するならこの文面」をファイルとログに出すだけ。
週の区切り（土〜金）は既存の材料パック jarvis_advisor_weekly_pack.py と同じ物を使う。

--input-dir の中身（置き場と形は仮置き。flow.json の未決を参照）:
  numbers.json  {"week_end": "YYYY-MM-DD", "items": [{"name", "current", "previous", "unit"}]}
  progress.md   「- YYYY-MM-DD 本文」の行
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import jarvis_advisor_weekly_pack as pack

REPO = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = REPO / "docs/AIエージェントチーム/700_コーチング支援室/712_アドバイザー週次パック係/output"

# 仮置き（未決 Q6）。松野さんが決めたら直す
LARGE_CHANGE_RATIO = 0.10
TOPIC_WORDS = ("融資", "金融機関", "銀行", "面談", "返済", "金利", "期限", "遅れ", "未定", "要確認")

# 秘密・口座情報・個人番号らしき行は読み捨てる（中身は出力にもログにも残さない）
SENSITIVE_RE = re.compile(
    r"口座|暗証|パスワード|マイナンバー|個人番号|password|token|secret|api[_ -]?key"
    r"|\d{7,}|\d{3,4}[- ]\d{4}[- ]\d{4}",
    re.IGNORECASE,
)
PROGRESS_RE = re.compile(r"^-\s*(\d{4}-\d{2}-\d{2})\s+(.+?)\s*$")


def write_private(path: Path, text: str) -> None:
    # 排他作成。既存の成果物やリンク先を上書きしない
    with open(path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(text)


def write_sample(source: Path, end: date) -> None:
    """架空の値だけの見本。"""
    numbers = {
        "week_end": end.isoformat(),
        "items": [
            {"name": "架空指標A", "current": 120, "previous": 100, "unit": "件"},
            {"name": "架空指標B", "current": 98, "previous": 100, "unit": "%"},
            {"name": "架空指標C", "current": 5, "previous": None, "unit": "件"},
        ],
    }
    progress = "".join(
        f"- {(end - timedelta(days=offset)).isoformat()} {text}\n"
        for offset, text in (
            (4, "架空の金融機関との面談の日程が未定"),
            (2, "架空の資料づくりを進めた"),
            (0, "架空の返済予定表を要確認"),
        )
    )
    write_private(source / "numbers.json", json.dumps(numbers, ensure_ascii=False, indent=2) + "\n")
    write_private(source / "progress.md", progress)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def load_numbers(path: Path, end: date) -> tuple[list[dict[str, Any]], int, list[str]]:
    """(指標, 除外した件数, 異常)。異常の文に入力の中身は入れない。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data["items"]
        if not isinstance(rows, list):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return [], 0, ["事業数値を読めない"]
    issues: list[str] = []
    if data.get("week_end") != end.isoformat():
        issues.append("事業数値の週が対象週と違う")
    items: list[dict[str, Any]] = []
    excluded = bad = 0
    for row in rows:
        if not isinstance(row, dict) or _number(row.get("current")) is None or not row.get("name"):
            bad += 1
            continue
        name, unit = str(row["name"]), str(row.get("unit") or "")
        if SENSITIVE_RE.search(f"{name} {unit}") or "\n" in name + unit:
            excluded += 1
            continue
        current, previous = row["current"], _number(row.get("previous"))
        diff = None if previous is None else current - previous
        large = diff is not None and (
            diff != 0 if previous == 0 else abs(diff) / abs(previous) >= LARGE_CHANGE_RATIO
        )
        items.append({"name": name, "unit": unit, "current": current,
                      "previous": previous, "diff": diff, "large": large})
    if bad:
        issues.append(f"事業数値の形が違う行 {bad}件")
    if not items:
        issues.append("事業数値が0件")
    return items, excluded, issues


def load_progress(path: Path, start: date, end: date) -> tuple[list[dict[str, str]], int, list[str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return [], 0, ["進捗ログを読めない"]
    rows: list[dict[str, str]] = []
    excluded = 0
    for line in text.splitlines():
        m = PROGRESS_RE.match(line)
        if not m:
            continue
        try:
            day = date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if not start <= day <= end:
            continue
        if SENSITIVE_RE.search(m.group(2)):
            excluded += 1
            continue
        rows.append({"date": m.group(1), "text": m.group(2)[:200]})
    return rows, excluded, [] if rows else ["対象週の進捗ログが0件"]


def pick_topics(numbers: list[dict[str, Any]], progress: list[dict[str, str]]) -> list[dict[str, str]]:
    """決まった条件で論点の候補を出す。重要かどうかは断定しない（人が確かめる）。"""
    topics: list[dict[str, str]] = []
    for n in numbers:
        if n["large"]:
            topics.append({"why": "数字の変化が大きい", "text": f"{n['name']}: {n['diff']:+g}{n['unit']}"})
        elif n["previous"] is None:
            topics.append({"why": "前の値が無く比べられない", "text": n["name"]})
    for p in progress:
        words = [w for w in TOPIC_WORDS if w in p["text"]]
        if words:
            topics.append({"why": "語: " + "・".join(words), "text": f"{p['date']} {p['text']}"})
    return topics


def build_draft(start: date, end: date, run_id: str, numbers: list, progress: list,
                topics: list, issues: list[str]) -> str:
    def value(v: Any, unit: str) -> str:
        return "—" if v is None else f"{v:g}{unit}"

    lines = [f"# アドバイザー週次報告パック（下書き） {start}〜{end}", "",
             f"run_id: {run_id} ／ 人の確認前 ／ 送らない", "", "## 1. 事業の数字"]
    lines += [f"- {n['name']}: {value(n['current'], n['unit'])}（前 {value(n['previous'], n['unit'])}）"
              for n in numbers] or ["- 材料なし"]
    lines += ["", "## 2. 主な進み具合"]
    lines += [f"- {p['date']} {p['text']}" for p in progress] or ["- 材料なし"]
    lines += ["", "## 3. 金融機関との折衝の論点（候補）"]
    lines += [f"- [ ] {t['text']}（{t['why']}）" for t in topics] or ["- 条件に当たる候補なし"]
    lines += ["", "## 4. 材料の欠け・異常"]
    lines += [f"- {i}" for i in issues] or ["- なし"]
    return "\n".join(lines) + "\n"


def run_trial(*, end: date, source: Path | None, sample: bool, output_root: Path | None = None) -> dict:
    root = output_root or OUTPUT_ROOT
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".trial.lock", "a", opener=lambda p, flags: os.open(p, flags, 0o600)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_id = datetime.now(pack.JST).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:12]
        out = root / run_id
        out.mkdir(mode=0o700)
        start = end - timedelta(days=6)
        if sample:
            source = out / "sample"
            source.mkdir(mode=0o700)
            write_sample(source, end)
        if source is None or not source.is_dir():
            numbers, progress, excluded = [], [], 0
            issues = ["入力の置き場が無い"]
        else:
            numbers, x1, i1 = load_numbers(source / "numbers.json", end)
            progress, x2, i2 = load_progress(source / "progress.md", start, end)
            excluded, issues = x1 + x2, i1 + i2
        if excluded:
            issues.append(f"秘密・口座・個人番号らしき行を除外 {excluded}件")

        topics = pick_topics(numbers, progress)
        if not numbers and not progress:
            status, next_node = "failed", "n02"
        else:
            status, next_node = ("partial" if issues else "success"), "n06"
        label = {"success": "成功", "partial": "部分成功", "failed": "失敗"}[status]

        texts: dict[str, str] = {}
        if status != "failed":
            write_private(out / "draft.md", build_draft(start, end, run_id, numbers, progress, topics, issues))
            texts["consult.txt"] = (
                f"【相談】712 アドバイザー週次パック\n\n論点の候補 {len(topics)}件の確認\n下書きは未送付\n\n"
                f"次: 人判断のみ\n担当メモ: 712 run_id {run_id}\n橋渡し: {out / 'draft.md'}\n"
            )
        if issues:
            texts["ops.txt"] = (
                "【障害】712 アドバイザー週次パック\n\n" + "\n".join(issues) + f"\n\nrun_id {run_id}\n"
            )
        texts["report.txt"] = (
            f"【報告】712 アドバイザー週次パック・試運転\n\n結果: {label}\n"
            + ("下書きなし\n" if status == "failed" else "下書きは人の確認待ち\n")
            + f"run_id {run_id}\n"
        )
        channels = {"consult.txt": "#consult", "ops.txt": "#ops", "report.txt": "#report"}
        log = [f"run_id={run_id} period={start}..{end} result={status}",
               f"numbers={len(numbers)} progress={len(progress)} topics={len(topics)} excluded={excluded}"]
        for name, text in texts.items():
            write_private(out / name, text)
            log.append(f"--- 投稿するならこの文面（{channels[name]}・投稿していない）---\n{text.rstrip()}")
        write_private(out / "run.log", "\n".join(log) + "\n")

        result = {
            "agent_id": "712", "run_id": run_id, "mode": "dry-run",
            "input_kind": "sample" if sample else "explicit_input_dir",
            "result": status, "period_start": start.isoformat(), "period_end": end.isoformat(),
            "numbers": len(numbers), "progress": len(progress), "topics": len(topics),
            "excluded": excluded, "output_dir": str(out), "log": str(out / "run.log"),
            "external_writes": False, "owner_review": "pending", "next_node": next_node,
        }
        write_private(out / "run.json", json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="既定。本番の動きは無い")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--sample", action="store_true", help="架空の見本で動かす")
    group.add_argument("--input-dir", type=Path, help="numbers.json と progress.md のフォルダ")
    ap.add_argument("--end", type=date.fromisoformat, default=None, help="金締の金曜（省略時は直近の金曜）")
    args = ap.parse_args(argv)
    end = args.end or pack.kinshu_range()[1]
    try:
        result = run_trial(end=end, source=args.input_dir, sample=args.sample)
    except BlockingIOError:
        print(json.dumps({"agent_id": "712", "result": "failed", "reason": "already_running"}))
        return 2
    except OSError:
        print(json.dumps({"agent_id": "712", "result": "failed", "reason": "artifact_write_failed"}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result["result"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())

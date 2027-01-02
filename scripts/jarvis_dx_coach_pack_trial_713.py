#!/usr/bin/env python3
"""713 総務・DXコーチ材料係の試運転（常に dry-run。AI は呼ばない）。

python3 scripts/jarvis_dx_coach_pack_trial_713.py --sample --end 2030-01-09
python3 scripts/jarvis_dx_coach_pack_trial_713.py --input-dir /path/to/dir --end 2030-01-09

指示文と道具の記録を読む → 秘密を外して整理 → 下書きと文面の案を output/<run_id>/ へ。
送信・投稿・削除・お金の操作・DB・Notion・カレンダー・Drive への書き込みの口は持たない。
承認（n07）より後の工程は動かさない。

--input-dir の中身（置き場と形は仮置き。flow.json の未決 Q2・Q3）:
  prompts.md  「- YYYY-MM-DD 本文」の行（仕事で使った指示文や困りごと）
  tools.json  {"items": [{"date": "YYYY-MM-DD", "tool", "status": "ok|ng|idle", "note"}]}
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = REPO / "docs/AIエージェントチーム/700_コーチング支援室/713_総務・DXコーチ材料係/output"
JST = timezone(timedelta(hours=9))

# 仮置き。松野さんが決めたら直す
CATEGORIES = (
    ("連絡・文書", ("メール", "返信", "文面", "議事録", "文書", "資料")),
    ("集計・記録", ("集計", "一覧", "表", "記録", "台帳")),
    ("自動化・道具", ("自動", "定時", "スクリプト", "ツール", "道具", "エラー")),
)
JUDGE_WORDS = ("判断", "迷", "どちら", "相談", "要確認")

# 秘密・個人情報・金額らしき行は読み捨てる（中身は出力にもログにも残さない）。機械判定なので漏れはあり得る
SENSITIVE_RE = re.compile(
    r"口座|暗証|パスワード|マイナンバー|個人番号|password|token|secret|api[_ -]?key|bearer"
    r"|\bsk-|\bghp_|xox[abp]-|AIza|[\w.+-]+@[\w-]+\.[\w.]+|https?://"
    r"|\d{7,}|\d{2,4}[- ]\d{3,4}[- ]\d{4}|[\d,]+\s*(?:万円|億円|円)",
    re.IGNORECASE,
)
PROMPT_RE = re.compile(r"^-\s*(\d{4}-\d{2}-\d{2})\s+(.+?)\s*$")
TOOL_STATUS = {"ok": "動いた", "ng": "異常", "idle": "使っていない"}


def latest_wednesday(today: date) -> date:
    return today - timedelta(days=(today.weekday() - 2) % 7)


def write_private(path: Path, text: str) -> None:
    # 排他作成。既存の成果物やリンク先を上書きしない
    with open(path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(text)


def write_sample(source: Path, end: date) -> None:
    """架空の値だけの見本。"""
    def day(back: int) -> str:
        return (end - timedelta(days=back)).isoformat()

    write_private(source / "prompts.md", "".join(f"- {day(b)} {t}\n" for b, t in (
        (5, "架空の返信の文面を短くしたい"),
        (3, "架空の一覧の集計を毎週手で直している"),
        (2, "架空の返信の文面を短くしたい"),
        (0, "架空の自動化をどちらの道具で作るか迷う"),
    )))
    write_private(source / "tools.json", json.dumps({"items": [
        {"date": day(4), "tool": "架空ツールA", "status": "ok", "note": "週次の整理に使用"},
        {"date": day(1), "tool": "架空ツールB", "status": "idle", "note": "今週は未使用"},
    ]}, ensure_ascii=False, indent=2) + "\n")


def load_prompts(path: Path, start: date, end: date) -> tuple[list[dict], int, list[str]]:
    """(指示文, 除外した件数, 欠け)。同じ本文は1件にまとめて回数を数える。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return [], 0, ["指示文を読めない"]
    rows: dict[str, dict] = {}
    excluded = 0
    for line in text.splitlines():
        m = PROMPT_RE.match(line)
        if not m:
            continue
        try:
            day = date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if not start <= day <= end:
            continue
        body = m.group(2)
        if SENSITIVE_RE.search(body):
            excluded += 1
            continue
        key = re.sub(r"\s+", "", body)
        if key in rows:
            rows[key]["count"] += 1
        else:
            category = next((c for c, words in CATEGORIES if any(w in body for w in words)), "その他")
            rows[key] = {"text": body[:200], "category": category, "count": 1,
                         "judge": any(w in body for w in JUDGE_WORDS)}
    return list(rows.values()), excluded, [] if rows else ["対象週の指示文が0件"]


def load_tools(path: Path, start: date, end: date) -> tuple[list[dict], int, list[str]]:
    try:
        items = json.loads(path.read_text(encoding="utf-8"))["items"]
        if not isinstance(items, list):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return [], 0, ["道具の記録を読めない"]
    rows: list[dict] = []
    excluded = bad = 0
    for item in items:
        try:
            day = date.fromisoformat(item["date"])
            tool, status = str(item["tool"]), item["status"]
            note = str(item.get("note") or "")
            if status not in TOOL_STATUS or not tool:
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            bad += 1
            continue
        if not start <= day <= end:
            continue
        if SENSITIVE_RE.search(f"{tool} {note}"):
            excluded += 1
            continue
        rows.append({"tool": " ".join(tool.split())[:60], "status": status,
                     "note": " ".join(note.split())[:200]})
    issues = [f"道具の記録の形が違う行 {bad}件"] if bad else []
    if not rows:
        issues.append("対象週の道具の記録が0件")
    return rows, excluded, issues


def build_draft(start: date, end: date, run_id: str, prompts: list, tools: list, issues: list) -> str:
    lines = [f"# DXコーチ週次材料（下書き） {start}〜{end}", "",
             f"run_id: {run_id} ／ 人の確認前（未確定） ／ 送らない", "", "## 1. 仕事の困りごと・指示文"]
    for category in [c for c, _ in CATEGORIES] + ["その他"]:
        group = [p for p in prompts if p["category"] == category]
        if group:
            lines += ["", f"### {category}"]
            lines += [f"- {p['text']}" + (f"（{p['count']}回）" if p["count"] > 1 else "") for p in group]
    if not prompts:
        lines.append("- 材料なし")
    lines += ["", "## 2. 道具の使われ方"]
    lines += [f"- {t['tool']}: {TOOL_STATUS[t['status']]} {t['note']}".rstrip() for t in tools] or ["- 材料なし"]
    lines += ["", "## 3. 相談アジェンダの候補（優先度は未定）"]
    agenda = [f"- [ ] {p['text']}（{'判断が要る' if p['judge'] else '繰り返し出た'}）"
              for p in prompts if p["judge"] or p["count"] > 1]
    agenda += [f"- [ ] {t['tool']} を使っていない理由を確かめる" for t in tools if t["status"] == "idle"]
    lines += agenda or ["- 条件に当たる候補なし"]
    lines += ["", "## 4. 材料の欠け・未確認"]
    lines += [f"- {i}" for i in issues] or ["- なし"]
    return "\n".join(lines) + "\n"


def run_trial(*, end: date, source: Path | None, sample: bool, output_root: Path | None = None) -> dict:
    root = output_root or OUTPUT_ROOT
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".trial.lock", "a", opener=lambda p, flags: os.open(p, flags, 0o600)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_id = datetime.now(JST).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:12]
        out = root / run_id
        out.mkdir(mode=0o700)
        start = end - timedelta(days=6)
        if sample:
            source = out / "sample"
            source.mkdir(mode=0o700)
            write_sample(source, end)
        if source is None or not source.is_dir():
            prompts, tools, excluded, issues = [], [], 0, ["入力の置き場が無い"]
        else:
            prompts, x1, i1 = load_prompts(source / "prompts.md", start, end)
            tools, x2, i2 = load_tools(source / "tools.json", start, end)
            excluded, issues = x1 + x2, i1 + i2
        if excluded:
            issues.append(f"秘密・個人情報・金額らしき行を除外 {excluded}件")

        anomalies = [t["tool"] for t in tools if t["status"] == "ng"]
        # 仮置き（未決 Q6）: 道具の異常がある週は下書きを保留する
        if not prompts and not tools:
            status, next_node, held = "failed", "n02", False
        elif anomalies:
            status, next_node, held = "partial", "n10", True
        else:
            status, next_node, held = ("partial" if issues else "success"), "n07", False
        label = {"success": "成功", "partial": "部分成功", "failed": "失敗"}[status]
        drafted = status != "failed" and not held
        judges = [p for p in prompts if p["judge"]]

        texts: dict[str, str] = {}
        if drafted:
            write_private(out / "draft.md", build_draft(start, end, run_id, prompts, tools, issues))
        if drafted and judges:
            texts["consult.txt"] = (
                f"【相談】713 DXコーチ材料\n\n判断が要る論点 {len(judges)}件\n下書きは未承認\n\n"
                f"次: 人判断のみ\n担当メモ: 713 run_id {run_id}\n橋渡し: {out / 'draft.md'}\n"
            )
        ops = issues + ([f"道具の異常 {len(anomalies)}件（下書きは保留）"] if anomalies else [])
        if ops:
            texts["ops.txt"] = "【障害】713 DXコーチ材料\n\n" + "\n".join(ops) + f"\n\nrun_id {run_id}\n"
        state = "下書きは未承認（未確定）" if drafted else ("下書きは保留" if held else "下書きなし")
        texts["report.txt"] = f"【報告】713 DXコーチ材料・試運転\n\n結果: {label}\n{state}\nrun_id {run_id}\n"

        channels = {"consult.txt": "#consult", "ops.txt": "#ops", "report.txt": "#report"}
        log = [f"run_id={run_id} period={start}..{end} result={status}",
               f"prompts={len(prompts)} tools={len(tools)} anomalies={len(anomalies)} excluded={excluded}"]
        for name, text in texts.items():
            write_private(out / name, text)
            log.append(f"--- 投稿するならこの文面（{channels[name]}・投稿していない）---\n{text.rstrip()}")
        write_private(out / "run.log", "\n".join(log) + "\n")

        result = {
            "agent_id": "713", "run_id": run_id, "mode": "dry-run",
            "input_kind": "sample" if sample else "explicit_input_dir",
            "result": status, "period_start": start.isoformat(), "period_end": end.isoformat(),
            "prompts": len(prompts), "tools": len(tools), "anomalies": len(anomalies),
            "judge_items": len(judges), "excluded": excluded, "draft": drafted, "held": held,
            "output_dir": str(out), "external_writes": False, "approval": "pending", "next_node": next_node,
        }
        write_private(out / "run.json", json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="既定。本番の動きは無い")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--sample", action="store_true", help="架空の見本で動かす")
    group.add_argument("--input-dir", type=Path, help="prompts.md と tools.json のフォルダ")
    ap.add_argument("--end", type=date.fromisoformat, default=None, help="対象週の最終日（省略時は直近の水曜）")
    ap.add_argument("--output-root", type=Path, default=None, help="結果の置き場（省略時は 713 の output/）")
    args = ap.parse_args(argv)
    end = args.end or latest_wednesday(datetime.now(JST).date())
    try:
        result = run_trial(end=end, source=args.input_dir, sample=args.sample, output_root=args.output_root)
    except BlockingIOError:
        print(json.dumps({"agent_id": "713", "result": "failed", "reason": "already_running"}))
        return 2
    except OSError:
        print(json.dumps({"agent_id": "713", "result": "failed", "reason": "artifact_write_failed"}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result["result"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())

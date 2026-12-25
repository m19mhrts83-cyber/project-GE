#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""513 需給・ペルソナ材料係 — 試運転（dry-run 専用・読むだけ）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_demand_persona_trial_513.py trial           # 需給ノートと案件の台帳を読んで点検
  python3 scripts/jarvis_demand_persona_trial_513.py trial --no-db   # 台帳を読まない（ノートだけ）
  python3 scripts/jarvis_demand_persona_trial_513.py trial --sample  # 架空の値で動かす（ネット・実ファイルに触れない）
  python3 scripts/jarvis_demand_persona_trial_513.py status          # 直近の試運転の要約

守ること（試運転）:
  読むだけ。送信しない（Slack に出さない）・削除しない・お金に触れない・Supabase へ書かない
  （select だけ）・ノートも書き換えない・Google Drive からの取込もしない。--apply は存在しない。
  調査はしない（需給は Grok S3、ペルソナは S5 の仕事。513 は届いた材料の欠けと反映を点検する）。
  読む物: (1) ☆Real_Estate_Pick の *_S3.md（ローカル） (2) kurashift_re_deals
  解析と案件の照合は既存の jarvis_kurashift_obsidian_pick_sync の関数を再利用する（作り直さない）。
  読めない・ノート0件は「問題なし」にせず failed（終了コード 1）。台帳を読まない回は partial。
記録: ~/.jarvis_state/513/（runs/<run_id>.json・daily_log.jsonl・latest.json）。リポの外。
  物件名が入りうるのでノート名は run の記録だけに置き、画面の要約には件数だけ出す。
停止: JARVIS_DEMAND_PERSONA_513_DISABLE=1
正本: docs/AIエージェントチーム/500_不動産パイプライン実行室/513_需給・ペルソナ材料係/CLAUDE.md
工程番号は同フォルダ flow.json の n01〜n08 に合わせる。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_obsidian_pick_sync as pick  # noqa: E402

JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / ".jarvis_state" / "513"

# 以下の2つは仮置き（flow.json の Q3・Q4。松野さんの決定で直す）
NEED_STAGES = ("replied", "researching", "viewing")  # 材料が要る段階
MAX_AGE_DAYS = 90  # これより古い需給ノートは「古い」
VERDICTS = ("go", "hold", "pass")
PERSONA_KEYS = {"age": "年代", "layout": "間取り", "rent_range": "家賃帯", "parking": "駐車場", "target_class": "層"}


def now_jst(override: str | None = None) -> datetime:
    return datetime.fromisoformat(override) if override else datetime.now(JST)


def load_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as e:
        return None, f"unreadable:{type(e).__name__}"


# ---------- n02 材料と台帳の読み取り ----------
def read_notes(pick_dir: Path) -> tuple[list[dict[str, Any]], int, int]:
    """(需給ノート, 対象外の数, 読めない数)。対象外＝frontmatter の type が s3_supply でない物。"""
    notes: list[dict[str, Any]] = []
    skipped = unreadable = 0
    for p in sorted(pick_dir.glob("*_S3.md")):
        if "旧" in p.name:
            continue
        try:
            with contextlib.redirect_stdout(io.StringIO()):  # 解析の WARN はファイル名を含むので出さない
                data = pick.parse_s3_file(p)
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            unreadable += 1
            continue
        if not data:
            skipped += 1
            continue
        data["_text"] = text
        notes.append(data)
    return notes, skipped, unreadable


class MemoryDeals:
    """読み終えた台帳の行に、既存の照合関数（find_matching_deal）が使う呼び方だけを用意する。書き込みは無い。"""

    def __init__(self, rows: list[dict[str, Any]]):
        self.rows = rows

    def table(self, _name: str) -> "MemoryDeals._Query":
        return MemoryDeals._Query(list(self.rows))

    class _Query:
        def __init__(self, rows):
            self.rows, self.single = rows, False

        def select(self, *_a):
            return self

        def eq(self, key, value):
            self.rows = [r for r in self.rows if r.get(key) == value]
            return self

        def in_(self, key, values):
            self.rows = [r for r in self.rows if r.get(key) in values]
            return self

        def maybe_single(self):
            self.single = True
            return self

        def execute(self):
            data = (self.rows[0] if self.rows else None) if self.single else self.rows
            return type("R", (), {"data": data})()


def fetch_deals() -> list[dict[str, Any]]:
    """kurashift_re_deals を select するだけ。"""
    sb = pick.sb_client()
    rows: list[dict[str, Any]] = []
    while True:
        page = (sb.table("kurashift_re_deals").select("id,title,status,stage,summary_json")
                .order("id").range(len(rows), len(rows) + 999).execute().data or [])
        rows += page
        if len(page) < 1000:
            return rows


# ---------- n03〜n05 届いた材料の欠けを見る ----------
def check_supply_research(note: dict[str, Any]) -> list[str]:
    """n03: S3 の公開データ調査（供給・人口・家賃の妥当性）が節として在るか。中身の正しさは見ない。"""
    heads = "\n".join(re.findall(r"^(?:##+\s*|-\[).*$", note.get("_text", ""), re.MULTILINE))
    gaps = []
    if not re.search(r"供給|賃貸物件数", heads):
        gaps.append("供給の件数")
    if not re.search(r"需要|人口", heads):
        gaps.append("需要・人口")
    if not re.search(r"家賃妥当性|競合分布|家賃相場", heads):
        gaps.append("家賃の妥当性")
    return gaps


def check_supply_summary(note: dict[str, Any], now: datetime) -> list[str]:
    """n04: 需給の結論（判定・家賃・質問・内見で確かめること・住所・日付）。"""
    gaps = []
    if note.get("verdict") not in VERDICTS:
        gaps.append("判定(go/hold/pass)")
    if note.get("rent_conservative_man") is None:
        gaps.append("保守の想定家賃")
    for key, word, label in (("hearing_questions", "ヒアリング確認", "ヒアリング質問"),
                             ("viewing_checks", "内見で確かめ", "内見で確かめること")):
        if note.get(key):
            continue
        # 本文にはあるのに取込の解析が拾えない形は、書き忘れと分ける
        gaps.append(f"{label}が台帳に写らない形" if word in note.get("_text", "") else label)
    if not note.get("address"):
        gaps.append("住所")
    d = note_date(note)
    if d is None:
        gaps.append("日付")
    elif (now.date() - d).days > MAX_AGE_DAYS:
        gaps.append(f"古い({MAX_AGE_DAYS}日超)")
    return gaps


def check_persona(note: dict[str, Any]) -> list[str]:
    """n05: S5 のペルソナの1行（S3 ノートの s5_line）。"""
    persona = note.get("persona") or {}
    if not persona:
        return ["ペルソナの行なし"]
    return [f"ペルソナの{label}" for key, label in PERSONA_KEYS.items() if not persona.get(key)]


def note_date(note: dict[str, Any]) -> date | None:
    for s in (note.get("updated_at"), note.get("filename")):
        m = re.match(r"(\d{4}-\d{2}-\d{2})", str(s or ""))
        if m:
            try:
                return date.fromisoformat(m.group(1))
            except ValueError:
                continue
    return None


# ---------- n07 台帳への反映を確かめる（書かない） ----------
def match_notes(notes: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    """各ノートに deal_id と照合の方法を付ける。"""
    sb = MemoryDeals(rows)
    by_id = {r["id"]: r for r in rows}
    reflected = {}
    for r in rows:
        src = (((r.get("summary_json") or {}).get("s3_investigation")) or {}).get("source_file")
        if src:
            reflected[src] = r["id"]
    for n in notes:
        given = str(n.get("deal_id") or "")
        if given in by_id:
            n["_deal"], n["_how"] = given, "deal_id"
        elif n.get("filename") in reflected:
            n["_deal"], n["_how"] = reflected[n["filename"]], "反映済みの記録"
        else:
            deal = pick.find_matching_deal(sb, n)
            n["_deal"], n["_how"] = (deal["id"], "地名で推定(要確認)") if deal else (None, "当たらない")


def reflection_state(note: dict[str, Any], deal: dict[str, Any]) -> str:
    """反映済／未反映／反映が古い。ノートの保存と台帳への反映は別の成功として見る。"""
    s3 = ((deal.get("summary_json") or {}).get("s3_investigation")) or {}
    if not s3:
        return "未反映"
    if s3.get("source_file") != note.get("filename"):
        return "反映が古い"
    same = all(s3.get(k) == note.get(k) for k in ("verdict", "updated_at", "rent_conservative_man"))
    return "反映済" if same else "反映が古い"


def check_reflection(notes: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {r["id"]: r for r in rows}
    latest: dict[str, dict[str, Any]] = {}
    for n in sorted(notes, key=lambda x: (note_date(x) or date.min, x.get("filename") or "")):
        if n.get("_deal"):
            latest[n["_deal"]] = n  # 同じ案件は新しい版だけを比べる
    states = [{"deal_id": d, "note": n.get("filename"), "how": n.get("_how"),
               "state": reflection_state(n, by_id[d])} for d, n in latest.items()]
    need = [r for r in rows if r.get("stage") in NEED_STAGES]
    missing = [r["id"] for r in need
               if r["id"] not in latest and not ((r.get("summary_json") or {}).get("s3_investigation"))]
    return {"states": states, "need_count": len(need), "missing_material": missing,
            "unmatched": [n.get("filename") for n in notes if not n.get("_deal")],
            "guessed": sum(1 for s in states if s["how"].startswith("地名"))}


def count(states: list[dict[str, Any]], name: str) -> int:
    return sum(1 for s in states if s["state"] == name)


def build_report(summary: dict[str, Any]) -> str:
    """n08: 出すはずの文面（送らない）。物件名・金額は入れない。"""
    lines = [f"【513 需給・ペルソナ材料】{summary['status']}",
             f"・需給ノート {summary['notes']}件｜欠けあり {summary['notes_with_gaps']}件"]
    if summary["db"] == "read":
        lines.append(f"・材料が要る案件 {summary['need']}件｜材料なし {summary['missing_material']}件")
        lines.append(f"・台帳: 反映済 {summary['reflected']}｜未反映 {summary['unreflected']}｜古い {summary['stale']}｜案件に当たらない {summary['unmatched']}")
    else:
        lines.append("・台帳は読んでいない（反映と材料なしは未確認）")
    return "\n".join(lines)


def sample_inputs(now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """架空のノートと案件（実在しない地名・値）。"""
    def note(name, deal, persona=True, rent=5.0):
        return {"filename": name, "deal_id": deal, "verdict": "go", "address": "架空県見本市",
                "updated_at": now.date().isoformat(), "rent_conservative_man": rent,
                "hearing_questions": ["q"], "viewing_checks": ["c"],
                "persona": {k: "x" for k in PERSONA_KEYS} if persona else {},
                "_text": "## 供給その1\n## 需要_統計\n## 家賃妥当性\n"}
    d = now.date().isoformat()
    a, b, c = ("00000000-0000-4000-8000-00000000000%d" % i for i in (1, 2, 3))
    n1, n2 = note(f"{d}_見本市_見本A_S3.md", a), note(f"{d}_見本市_見本B_S3.md", b, persona=False, rent=None)
    rows = [{"id": a, "title": "見本A", "status": "viewing", "stage": "viewing",
             "summary_json": {"s3_investigation": {"source_file": n1["filename"], "verdict": "go",
                                                   "updated_at": d, "rent_conservative_man": 5.0}}},
            {"id": b, "title": "見本B", "status": "info", "stage": "replied", "summary_json": {}},
            {"id": c, "title": "見本C", "status": "info", "stage": "researching", "summary_json": {}}]
    return [n1, n2], rows


def run_trial(state_dir: Path, now: datetime, env: dict[str, str], *, sample: bool = False,
              use_db: bool = True, pick_dir: Path | None = None,
              fetch: Callable[[], list[dict[str, Any]]] | None = None,
              trigger: str = "手動（試運転・dry-run）") -> dict[str, Any]:
    run_id = now.strftime("%Y%m%dT%H%M%S") + ("-sample" if sample else "")
    base = {"run_id": run_id, "mode": "dry-run", "sample": sample, "started_at": now.isoformat(),
            "writes": "台帳・ノート・Slack には何も書かない／送らない"}
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "trigger": trigger}]
    if env.get("JARVIS_DEMAND_PERSONA_513_DISABLE", "").strip() in ("1", "true", "yes"):
        return {**base, "status": "skipped_disabled", "summary": {"failures": []}, "steps": steps}

    failures: list[str] = []
    degraded: list[str] = []
    notes: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    db = "not_read"
    skipped = unreadable = 0
    if sample:
        notes, rows = sample_inputs(now)
        db = "read"
    else:
        folder = pick_dir or pick.default_pick_dir(env)
        if not folder.is_dir():
            failures.append("需給ノートのフォルダが無い")
        else:
            notes, skipped, unreadable = read_notes(folder)
            if not notes:
                failures.append("需給ノートが0件")
        if unreadable:
            degraded.append(f"読めないノート {unreadable}件")
        has_keys = bool(env.get("JARVIS_SUPABASE_URL") and env.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY"))
        if use_db and (fetch or has_keys):
            try:
                rows = (fetch or fetch_deals)()
                db = "read"
                if not rows:
                    failures.append("台帳が0件（読み取りの異常とみなす）")
            except (Exception, SystemExit) as e:  # noqa: BLE001 — 種類だけ記録
                failures.append(f"台帳の読み取り失敗:{type(e).__name__}")
                db = "failed"
        else:
            degraded.append("台帳を読んでいない" + ("" if not use_db else "（鍵なし）"))
    steps.append({"step": "n02", "state": "executed", "notes": len(notes), "skipped_other_type": skipped,
                  "unreadable": unreadable, "db": db, "deals": len(rows)})

    items = [{"note": n.get("filename"), "n03": check_supply_research(n),
              "n04": check_supply_summary(n, now), "n05": check_persona(n)} for n in notes]
    for step in ("n03", "n04", "n05"):
        gaps: dict[str, int] = {}
        for it in items:
            for g in it[step]:
                gaps[g] = gaps.get(g, 0) + 1
        steps.append({"step": step, "state": "executed" if notes else "skipped",
                      "checked": len(items), "with_gaps": sum(1 for it in items if it[step]), "gaps": gaps})

    with_gaps = [it for it in items if it["n03"] or it["n04"] or it["n05"]]
    steps.append({"step": "n06", "state": "not_run", "reason": "人が見る（送らない・依頼しない）",
                  "review_count": len(with_gaps)})

    refl: dict[str, Any] | None = None
    if db == "read" and rows:
        match_notes(notes, rows)
        refl = check_reflection(notes, rows)
        steps.append({"step": "n07", "state": "executed", "note": "反映の点検だけ（書かない）",
                      "would_reflect": count(refl["states"], "未反映") + count(refl["states"], "反映が古い"),
                      **refl})
    else:
        steps.append({"step": "n07", "state": "skipped", "reason": "台帳が読めていないので未確認"})

    status = "failed" if failures else ("partial" if degraded else "ok")
    states = refl["states"] if refl else []
    summary = {"status": status, "db": db, "notes": len(notes), "notes_with_gaps": len(with_gaps),
               "need": refl["need_count"] if refl else None,
               "missing_material": len(refl["missing_material"]) if refl else None,
               "reflected": count(states, "反映済") if refl else None,
               "unreflected": count(states, "未反映") if refl else None,
               "stale": count(states, "反映が古い") if refl else None,
               "unmatched": len(refl["unmatched"]) if refl else None,
               "guessed": refl["guessed"] if refl else None,
               "failures": failures, "degraded": degraded}
    steps.append({"step": "n08", "state": "not_run", "reason": "Slack は送信しない（試運転）",
                  "would_post": "#ops" if failures else "#report", "text": build_report(summary)})
    return {**base, "status": status, "summary": summary, "steps": steps, "items": with_gaps}


def save_run(result: dict[str, Any], state_dir: Path) -> Path:
    (state_dir / "runs").mkdir(parents=True, exist_ok=True)
    p = state_dir / "runs" / f"{result['run_id']}.json"
    body = json.dumps(result, ensure_ascii=False, indent=2)
    p.write_text(body, encoding="utf-8")
    if not result.get("sample") and result["status"] != "skipped_disabled":
        (state_dir / "latest.json").write_text(body, encoding="utf-8")
    with (state_dir / "daily_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": result["run_id"], "status": result["status"],
                            "sample": result.get("sample", False), "summary": result.get("summary")},
                           ensure_ascii=False) + "\n")
    return p


def format_summary(r: dict[str, Any]) -> str:
    head = f"【513 需給・ペルソナ材料係（試運転 dry-run）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    s = r["summary"]
    lines = [head, *build_report(s).split("\n")[1:]]
    gaps = {g: c for st in r["steps"] if st["step"] in ("n03", "n04", "n05") for g, c in st["gaps"].items()}
    if gaps:
        lines.append("・欠けの内訳: " + "／".join(f"{g} {c}" for g, c in sorted(gaps.items(), key=lambda x: -x[1])))
    if s.get("guessed"):
        lines.append(f"・地名で当てた案件 {s['guessed']}件（要確認）")
    lines.append(f"・失敗 {len(s['failures'])}件｜送信0・書き込み0")
    lines += [f"  - {x}" for x in s["failures"] + s["degraded"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="513 需給・ペルソナ材料（試運転・読むだけ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trial", help="試運転を1回（dry-run）")
    t.add_argument("--sample", action="store_true", help="架空の値で動かす")
    t.add_argument("--no-db", action="store_true", help="台帳を読まない")
    t.add_argument("--pick-dir", type=Path, help="需給ノートのフォルダ（既定は取込スクリプトと同じ）")
    t.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    t.add_argument("--json", action="store_true")
    s = sub.add_parser("status", help="直近の試運転の要約")
    for p in (t, s):
        p.add_argument("--state-dir", type=Path,
                       default=Path(os.environ.get("DEMAND513_STATE_DIR", DEFAULT_STATE)))
    a = ap.parse_args(argv)

    if a.cmd == "status":
        d, err = load_json(a.state_dir / "latest.json")
        if d is None:
            print(f"試運転の記録なし（{err}）")
            return 1
        print(format_summary(d))
        return 0

    a.state_dir.mkdir(parents=True, exist_ok=True)
    result = run_trial(a.state_dir, now_jst(a.now), dict(os.environ), sample=a.sample,
                       use_db=not a.no_db, pick_dir=a.pick_dir)
    path = save_run(result, a.state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else format_summary(result))
    print(f"記録: {path}", file=sys.stderr)
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())

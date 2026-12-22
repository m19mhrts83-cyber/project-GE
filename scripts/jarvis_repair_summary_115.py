#!/usr/bin/env python3
"""115 修繕進捗要約係 の試運転（dry-run）。AI は呼ばない。

  python3 scripts/jarvis_repair_summary_115.py run --dry-run [--date YYYY-MM-DD] [--days 30] [--wait-days 3]
  python3 scripts/jarvis_repair_summary_115.py review [--out DIR]    # 未決=赤・仮置き=黄の流れ図（HTML）

読むもの（読むだけ）:
  パートナーとのやり取り正本 … <YORITOORI_BASE_PATH>/P*/5.やり取り.md（見出し「### 日時｜相手｜向き｜要旨」）
  物件ごとの修繕の記録 … <YORITOORI_BASE_PATH>/A*/5.やり取り_修繕.md
  判断ログの写し … apps/jarvis-dashboard/data/agentDecisions.json（115 の分）
  置き場は YORITOORI_BASE_PATH → JARVIS_ONEDRIVE_ROOT 配下の既定の場所の順。秘密は読まない・出さない。

試運転で「しない」こと: Gmail・Slack・Web に触る／送信／本番の表（OneDrive の記録・台帳）への書き込み／
ログイン／お金／削除／定時の登録。AI も呼ばない（紐付けと要約は決まった規則だけの仮の版）。
書く所は 2 つだけ（どちらもリポの追跡の外）:
  output/（この社員フォルダ。要約と Slack の下書き。送らない）
  ~/.jarvis_state/115/（実行記録。件数と状態だけで、相手や物件の名前は書かない）

終了コード: success=0・partial=1・failed=2。
工程（flow.json と同じ番号）:
  n01 起動  n10 採用済み基準を読む  n02 修繕の連絡を読む  n03 修繕の記録を読む  n04 紐付け
  n05 要約と未確認  n06 下書きを残す  n07 人の確認  n08 本番反映（しない）  n09 報告の下書き
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
ROOM = REPO / "docs/AIエージェントチーム/100_連絡・物件動向把握室/115_修繕進捗要約係"
FLOW = ROOM / "flow.json"
OUTPUT = ROOM / "output"
DEFAULT_STATE = Path.home() / ".jarvis_state" / "115"
DECISIONS_COPY = REPO / "apps/jarvis-dashboard/data/agentDecisions.json"
PARTNER_BASE_REL = "215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"

HEADING_RE = re.compile(r"^###\s+(\d{4}/\d{2}/\d{2})(?:\s+(\d{2}:\d{2}))?\s*｜\s*([^｜]*)\s*｜\s*([^｜]*)\s*｜\s*(.*)$")
INDEX_ROW_RE = re.compile(r"^\|\s*(\d{4}[/-]\d{2}[/-]\d{2}|\d{1,2}/\d{1,2})\s*\|")
SECRET_RE = re.compile(r"xox[bpa]-|sk-[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}|sb_secret_|-----BEGIN|https://hooks\.slack\.com/")
# 修繕の連絡の見分け方（仮置き U2。本番は松野さんの選択で変える）
REPAIR_WORDS = ("修繕", "工事", "見積", "補修", "原状回復", "雨漏り", "漏水", "施工", "現地調査", "交換", "修理")
BODY_CHARS = 600  # 見出しの下の本文は先頭だけ見る
SENT, RECEIVED = "自分から送信", "相手から返信"


def now_jst() -> datetime:
    return datetime.now(JST)


def step(nid: str, status: str, note: str, **data) -> dict:
    """1工程の結果。status は ok／partial／skip／manual／failed。"""
    return {"node": nid, "status": status, "note": note, **data}


def base_dir(env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    p = (env.get("YORITOORI_BASE_PATH") or "").strip()
    if p:
        return Path(p).expanduser()
    root = (env.get("JARVIS_ONEDRIVE_ROOT") or "").strip()
    root_p = Path(root).expanduser() if root else Path.home() / "Library" / "CloudStorage" / "OneDrive-個人用"
    return root_p / PARTNER_BASE_REL


def parse_entries(text: str) -> list[dict]:
    """やり取り md を見出し単位に分ける。日付の無い見出しは無視。"""
    out, cur = [], None
    for line in text.splitlines():
        m = HEADING_RE.match(line)
        if m:
            cur = {"date": datetime.strptime(m.group(1), "%Y/%m/%d").date(), "party": m.group(3).strip(), "direction": m.group(4).strip(), "title": m.group(5).strip(), "body": ""}
            out.append(cur)
        elif line.startswith("### "):
            cur = None
        elif cur is not None and len(cur["body"]) < BODY_CHARS:
            cur["body"] += line + "\n"
    return out


def is_repair(entry: dict) -> bool:
    text = entry["title"] + "\n" + entry["body"][:BODY_CHARS]
    return any(w in text for w in REPAIR_WORDS)


def partner_name(dirname: str) -> str:
    return re.sub(r"^P\d+_", "", dirname)


# ---------------- n01 ----------------
def start(d: date) -> dict:
    return step("n01", "ok", f"手で試運転（{d.isoformat()}）。毎日10:30の定時の実行基盤は未決（U1）・定時は登録しない", trigger="manual")


# ---------------- n10 ----------------
def load_standards(decisions: Path = DECISIONS_COPY) -> dict:
    """採用済みの判断の件数だけ数える。読めない時は 0 件（基準なし）にしない。"""
    try:
        d = json.loads(decisions.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return step("n10", "partial", f"判断ログの写しが読めない（{type(e).__name__}）→ 基準なしとは扱わない", decisions=None)
    if d.get("status") != "ok":
        return step("n10", "partial", f"判断ログの写しが読取失敗の印（{d.get('status')}）→ 0件とは扱わない", decisions=None)
    n = len([r for r in d.get("by_agent", {}).get("115", []) if isinstance(r, dict)])
    return step("n10", "ok", f"判断ログ（115）{n}件。読むだけ。未判断・提案・見送りは数えない", decisions=n)


# ---------------- n02 ----------------
def read_messages(base: Path, today: date, days: int) -> tuple[dict, list[dict]]:
    """P*/5.やり取り.md から期間内の修繕の連絡を取る。置き場が読めない時は 0件にしない。"""
    if not base.is_dir():
        return step("n02", "failed", "やり取りの置き場が読めない → 0件とは扱わず止めて報告", files=None, entries=None, repair=None), []
    since = today - timedelta(days=days)
    files = unreadable = total = 0
    repair: list[dict] = []
    for f in sorted(base.glob("P*/5.やり取り.md")):
        try:
            entries = parse_entries(f.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            unreadable += 1
            continue
        files += 1
        for e in entries:
            if since <= e["date"] <= today:
                total += 1
                if is_repair(e):
                    repair.append({**e, "partner": partner_name(f.parent.name)})
    note = f"{files}ファイルを読み、直近{days}日の{total}件のうち修繕の連絡 {len(repair)}件"
    if unreadable:
        return step("n02", "partial", note + f"。読めないファイル {unreadable}件（0件扱いにしない）", files=files, entries=total,
                    repair=len(repair), unreadable=unreadable), repair
    if files == 0:
        return step("n02", "partial", "やり取りのファイルが1つも無い（置き場の中身が空）→ 0件とは扱わない", files=0, entries=0, repair=0), []
    return step("n02", "ok", note + "。見分けは語の一致だけの仮置き（U2）", files=files, entries=total, repair=len(repair), unreadable=0), repair


# ---------------- n03 ----------------
def read_cases(base: Path) -> tuple[dict, list[dict]]:
    """A*/5.やり取り_修繕.md の索引の行と、見出しのスレッドを数える。"""
    if not base.is_dir():
        return step("n03", "failed", "置き場が読めない → 0件とは扱わない", files=None, threads=None), []
    cases, files, unreadable = [], 0, 0
    for f in sorted(base.glob("A*/5.やり取り_修繕.md")):
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            unreadable += 1
            continue
        files += 1
        code = f.parent.name.split("_")[0]
        rows = [ln for ln in text.splitlines() if INDEX_ROW_RE.match(ln)]
        threads = [ln for ln in text.splitlines() if ln.startswith("### ")]
        cases.append({"code": code, "index_rows": len(rows), "threads": len(threads), "text": text})
    n_rows = sum(c["index_rows"] for c in cases)
    n_th = sum(c["threads"] for c in cases)
    if unreadable:
        return step("n03", "partial", f"{files}物件を読み、読めない {unreadable}件（0件扱いにしない）", files=files, index_rows=n_rows, threads=n_th), cases
    if files == 0:
        return step("n03", "partial", "物件の修繕ファイルが1つも無い → 0件とは扱わない", files=0, index_rows=0, threads=0), []
    return step("n03", "ok", f"{files}物件の修繕ファイル。索引の行 {n_rows}・スレッド {n_th}。記録は少なく、進行中の工事台帳としては未整備（U4）",
                files=files, index_rows=n_rows, threads=n_th), cases


# ---------------- n04 ----------------
def match(repair: list[dict], cases: list[dict]) -> dict:
    """相手の名前が物件の修繕ファイルに載っているか、だけで仮に紐付ける（AI は呼ばない）。"""
    matched = 0
    for r in repair:
        r["cases"] = [c["code"] for c in cases if r["partner"] and r["partner"] in c["text"]]
        matched += bool(r["cases"])
    un = len(repair) - matched
    st = "ok" if un == 0 else "partial"
    return step("n04", st, f"修繕の連絡 {len(repair)}件のうち、物件の記録に相手の名前がある物 {matched}件・無い物 {un}件"
                "（無い物は『紐付け未確認』のまま出す。工事ごとの突き合わせは AI の仕事で試運転ではしない）", matched=matched, unmatched=un)


# ---------------- n05 ----------------
def summarize(repair: list[dict], today: date, wait_days: int) -> tuple[dict, list[dict]]:
    """相手ごとの要約と未確認（返信待ち）。直近の修繕の連絡が『自分から送信』で wait_days 以上経つ物。"""
    by: dict[str, list[dict]] = {}
    for r in repair:
        by.setdefault(r["partner"], []).append(r)
    rows = []
    for p, es in by.items():
        es.sort(key=lambda e: (e["date"]))
        last = es[-1]
        age = (today - last["date"]).days
        waiting = last["direction"] == SENT and age >= wait_days
        rows.append({"partner": p, "count": len(es), "last_date": last["date"], "last_direction": last["direction"],
                     "title": last["title"][:60], "age": age, "waiting": waiting, "cases": sorted({c for e in es for c in e.get("cases", [])})})
    rows.sort(key=lambda r: (not r["waiting"], -r["age"]))
    waiting = [r for r in rows if r["waiting"]]
    return step("n05", "ok", f"相手 {len(rows)}件・返信待ち（{wait_days}日以上）{len(waiting)}件。日数は仮置き（U3）、要約は規則だけの仮の版",
                partners=len(rows), waiting=len(waiting)), rows


def summary_text(rows: list[dict], today: date, wait_days: int, notes: list[str]) -> str:
    lines = [f"# 修繕の進み具合（試運転・{today.isoformat()}）", "", "※ 下書き。送っていません。本番の記録にも書いていません。", ""]
    lines += ["## 返信待ち（確かめる候補）", ""]
    w = [r for r in rows if r["waiting"]]
    lines += [f"- {r['partner']}：{r['last_date']:%m/%d}に送って{r['age']}日（{r['title']}）" for r in w] or ["- なし"]
    lines += ["", "## 相手ごとの直近", ""]
    for r in rows:
        lines.append(f"- {r['partner']}：{r['count']}件・最後 {r['last_date']:%m/%d}（{r['last_direction']}）"
                     + ("・物件の記録: " + "/".join(r["cases"]) if r["cases"] else "・物件の記録に名前なし"))
    if not rows:
        lines.append("- 該当なし")
    if notes:
        lines += ["", "## 読めなかった所"] + [f"- {n}" for n in notes]
    return "\n".join(lines) + "\n"


# ---------------- n06・n09 ----------------
def write_outputs(text: str, slack: str, today: date, out_dir: Path, write: bool) -> tuple[dict, dict]:
    if SECRET_RE.search(text) or SECRET_RE.search(slack):
        return step("n06", "failed", "下書きに秘密らしい文字列 → 出さない"), step("n09", "failed", "同上")
    if write:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"dryrun_{today:%Y%m%d}_summary.md").write_text(text, encoding="utf-8")
        (out_dir / f"dryrun_{today:%Y%m%d}_slack_draft.txt").write_text(slack, encoding="utf-8")
    n06 = step("n06", "ok", "要約を output/ に下書きとして残した（案件の記録・OneDrive には書かない。反映先は未決 U5）", chars=len(text))
    n09 = step("n09", "ok", "Slack の下書きを作った（送らない。#report か #consult かは仮置き U6）", chars=len(slack), sent=0)
    return n06, n09


def slack_draft(today: date, repair: list[dict], rows: list[dict], failed: bool) -> str:
    w = [r for r in rows if r["waiting"]]
    head = f"【115 修繕の進み具合（試運転・{today.isoformat()}）】※ 送っていません"
    if failed:
        return head + "\n読めなかった所があり、要約を出せませんでした（0件ではありません）。"
    return "\n".join([head, f"修繕の連絡 {len(repair)}件・相手 {len(rows)}件", f"返信待ち {len(w)}件" + ("（確かめる候補あり）" if w else "")])


# ---------------- 終わり方・実行 ----------------
def finish(steps: list[dict]) -> str:
    if any(s["status"] == "failed" for s in steps):
        return "failed"
    if any(s["status"] in ("partial", "manual") for s in steps):
        return "partial"
    return "success"


def run(d: date, *, dry_run: bool, base: Path | None = None, state_dir: Path = DEFAULT_STATE, out_dir: Path = OUTPUT,
        decisions: Path = DECISIONS_COPY, days: int = 30, wait_days: int = 3, write: bool = True) -> dict:
    if not dry_run:
        raise SystemExit("本番の実行はまだ受け付けません（--dry-run だけ。本番の出し方は未決 U1・U5）")
    base = base_dir() if base is None else base
    run_id = now_jst().strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    steps = [start(d), load_standards(decisions)]
    n02, repair = read_messages(base, d, days)
    n03, cases = read_cases(base)
    steps += [n02, n03]
    unread = n02["status"] == "failed" or n03["status"] == "failed"
    rows: list[dict] = []
    if unread:
        steps.append(step("n04", "skip", "読めなかったので紐付けない"))
        steps.append(step("n05", "failed", "要約を出さない（読めない物を 0件として要約しない）"))
    else:
        steps.append(match(repair, cases))
        n05, rows = summarize(repair, d, wait_days)
        steps.append(n05)
    notes = [s["note"] for s in (n02, n03) if s["status"] in ("partial", "failed")]
    text = summary_text(rows, d, wait_days, notes)
    n06, n09 = write_outputs(text, slack_draft(d, repair, rows, unread), d, out_dir, write and not unread)
    if unread:
        n06 = step("n06", "skip", "要約を出さないので下書きも残さない")
    steps += [n06, step("n07", "manual", "人が要約を確かめる工程。入口（音声・チャット・Slack）は未決（U7）。試運転では人を待たない"),
              step("n08", "skip", "本番の記録への反映はしない（反映先が未決 U5）"), n09]
    steps.sort(key=lambda s: int(s["node"][1:]))
    rec = {"run_id": run_id, "at": now_jst().isoformat(timespec="seconds"), "mode": "dry", "date": d.isoformat(),
           "days": days, "wait_days": wait_days, "steps": steps, "result": finish(steps),
           "writes": {"slack": 0, "gmail": 0, "network": 0, "onedrive": 0, "repo": 0}}
    if write:
        runs = state_dir / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        body = json.dumps(rec, ensure_ascii=False, indent=2)
        (runs / f"{run_id}.json").write_text(body, encoding="utf-8")
        (state_dir / "latest.json").write_text(body, encoding="utf-8")
    return rec


# ---------------- 流れ図（未決=赤・仮置き=黄） ----------------
COLORS = {"未決": ("#fecaca", "#b91c1c"), "仮置き": ("#fef08a", "#a16207"), "確定": ("#d1fae5", "#047857")}


def mark_of(node: dict) -> str:
    c = node.get("confirmed", "")
    return next((k for k in ("未決", "仮置き", "確定") if c.startswith(k)), "未決")


def review_html(flow: dict) -> str:
    cards = []
    for n in flow["nodes"]:
        m = mark_of(n)
        bg, bd = COLORS[m]
        cards.append(
            f'<div class="n" style="background:{bg};border-color:{bd}"><b>{n["number"]}</b> {html.escape(n["title"])}'
            f'<div class="s">{html.escape(n["actor"])}｜{html.escape(m)}｜{html.escape(n["implementation"])}</div>'
            f'<div class="c">{html.escape(n["confirmed"])}</div></div>')
    num = {n["id"]: n["number"] for n in flow["nodes"]}
    edges = "".join(f'<li>{num[e["from"]]} → {num[e["to"]]} {html.escape(e.get("condition", ""))}'
                    f'（{html.escape(e.get("kind", ""))}）</li>' for e in flow["edges"])
    qs = "".join(f'<li><b>{html.escape(u["id"])}</b> {html.escape(u["item"])}'
                 f'<div class="c">{html.escape(u.get("note", ""))}</div></li>' for u in flow["unconfirmed"] if u["id"].startswith("U"))
    return f"""<!doctype html><meta charset="utf-8"><title>115 修繕進捗要約係 流れ図（未決=赤・仮置き=黄）</title>
<style>body{{font-family:-apple-system,sans-serif;max-width:760px;margin:16px auto;padding:0 12px}}
.n{{border:2px solid;border-radius:8px;padding:8px 10px;margin:8px 0}}.s{{font-size:12px;color:#444}}.c{{font-size:12px;color:#222}}
.k span{{display:inline-block;padding:2px 8px;border-radius:6px;margin-right:6px}}li{{margin:4px 0}}</style>
<h1>115 修繕進捗要約係</h1><p>{html.escape(flow["title"])}（{html.escape(flow["version"])}）</p>
<p class="k"><span style="background:{COLORS['未決'][0]}">未決</span><span style="background:{COLORS['仮置き'][0]}">仮置き</span>
<span style="background:{COLORS['確定'][0]}">確定</span></p>
{''.join(cards)}<h2>つながり（番号は工程番号）</h2><ul>{edges}</ul><h2>人に聞くこと</h2><ul>{qs}</ul>"""


def write_review(out: Path, flow_path: Path = FLOW) -> Path:
    flow = json.loads(flow_path.read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    p = out / "flow-115.html"
    p.write_text(review_html(flow), encoding="utf-8")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--date", default=None, help="YYYY-MM-DD（既定は今日・JST）")
    r.add_argument("--days", type=int, default=30, help="さかのぼる日数（仮置き U3）")
    r.add_argument("--wait-days", type=int, default=3, help="返信待ちとみる日数（仮置き U3）")
    r.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    r.add_argument("--out-dir", type=Path, default=OUTPUT)
    v = sub.add_parser("review")
    v.add_argument("--out", type=Path, default=DEFAULT_STATE / "review")
    args = ap.parse_args(argv)
    if args.cmd == "review":
        print(write_review(args.out))
        return 0
    d = date.fromisoformat(args.date) if args.date else now_jst().date()
    rec = run(d, dry_run=args.dry_run, state_dir=args.state_dir, out_dir=args.out_dir, days=args.days, wait_days=args.wait_days)
    for s in rec["steps"]:
        print(f"{s['node']} [{s['status']}] {s['note']}")
    print(f"result={rec['result']} run_id={rec['run_id']} writes={rec['writes']}")
    return {"success": 0, "partial": 1, "failed": 2}[rec["result"]]


if __name__ == "__main__":
    sys.exit(main())

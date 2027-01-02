#!/usr/bin/env python3
"""115 修繕進捗要約係（運用・2026-12-25 松野さん決定）。AI は呼ばない。

  python3 scripts/jarvis_repair_summary_115.py run              # 本番（定時）: 要約を output/ に残し Slack へ出す
  python3 scripts/jarvis_repair_summary_115.py run --dry-run    # 試し: 同じ流れで Slack には出さない
  python3 scripts/jarvis_repair_summary_115.py review [--out DIR]    # 流れ図（HTML）

読むもの（読むだけ）:
  パートナーとのやり取り正本 … <YORITOORI_BASE_PATH>/P*/5.やり取り.md（見出し「### 日時｜相手｜向き｜要旨」）
  物件ごとの修繕の記録 … <YORITOORI_BASE_PATH>/A*/5.やり取り_修繕.md
  判断ログの写し … apps/jarvis-dashboard/data/agentDecisions.json（115 の分）
  置き場は YORITOORI_BASE_PATH → JARVIS_ONEDRIVE_ROOT 配下の既定の場所の順。秘密は読まない・出さない。

見分け方: 修繕の語がある連絡のうち、相手の名前が物件の修繕ファイルに載っている物を優先し、
語の一致だけの物は「要確認」に分ける。返信待ちは「自分から送信」が最後で3日以上（直近30日）。

反映するのは Slack と output/ だけ。台帳は作らず、本番の記録（OneDrive）には書かない。
Slack: 2026-12-11〜 正常（✅済）の #report は出さない（output/ と実行記録に残す。
  🟡途中は #report、読めない日は #ops、返信待ちは #consult に今までどおり出す。戻し: JARVIS_REPORT_QUIET_100=0）。旧: 毎回 #report。返信待ち（要確認でない相手）がある日だけ #consult にも。読めない日は #ops。
同じ日・同じチャンネルへは1回だけ。実行記録は ~/.jarvis_state/115/（件数と状態だけで、名前は書かない）。

終了コード: success=0・partial=1・failed=2。
工程（flow.json と同じ番号）:
  n01 起動  n10 採用済み基準を読む  n02 修繕の連絡を読む  n03 修繕の記録を読む  n04 紐付け
  n05 要約と返信待ち  n06 要約を残す  n07 人の確認（音声・チャット）  n08 記録への反映（しない）  n09 報告
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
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
# 修繕の連絡の見分け方（U2・決定: 語の一致を候補にし、物件の修繕ファイルに載った相手を優先。載っていない相手は「要確認」）
REPAIR_WORDS = ("修繕", "工事", "見積", "補修", "原状回復", "雨漏り", "漏水", "施工", "現地調査", "交換", "修理")
BODY_CHARS = 600  # 見出しの下の本文は先頭だけ見る
SENT = "自分から送信"
POSTER = REPO / "scripts" / "jarvis_slack_webhook_post.py"
TITLE = "【115 修繕進捗要約：修繕の返事待ちを拾う】"
LIST_MAX = 8  # Slack に名前を並べる上限（残りは件数）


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
def start(d: date, trigger: str = "manual") -> dict:
    return step("n01", "ok", f"{'定時' if trigger == 'schedule' else '手で'}起動（{d.isoformat()}・定時は毎日10:30の launchd）",
                trigger=trigger)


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
    return step("n02", "ok", note + "（語の一致。分け方は工程4）", files=files, entries=total, repair=len(repair), unreadable=0), repair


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
    return step("n03", "ok", f"{files}物件の修繕ファイル。索引の行 {n_rows}・スレッド {n_th}（台帳は作らない）",
                files=files, index_rows=n_rows, threads=n_th), cases


# ---------------- n04 ----------------
def match(repair: list[dict], cases: list[dict]) -> dict:
    """相手の名前が物件の修繕ファイルに載っているかで分ける。載っていない相手は「要確認」（AI は呼ばない）。"""
    matched = 0
    for r in repair:
        r["cases"] = [c["code"] for c in cases if r["partner"] and r["partner"] in c["text"]]
        matched += bool(r["cases"])
    un = len(repair) - matched
    return step("n04", "ok", f"修繕の連絡 {len(repair)}件のうち、物件の修繕ファイルに載った相手 {matched}件・語の一致だけ（要確認） {un}件",
                matched=matched, unmatched=un)


# ---------------- n05 ----------------
def summarize(repair: list[dict], today: date, wait_days: int) -> tuple[dict, list[dict]]:
    """相手ごとの要約と返信待ち。直近の修繕の連絡が『自分から送信』で wait_days 以上経つ物。

    confirmed=False（語の一致だけ）の相手は waiting にしても「要確認」側に出し、返信待ちには数えない。
    """
    by: dict[str, list[dict]] = {}
    for r in repair:
        by.setdefault(r["partner"], []).append(r)
    rows = []
    for p, es in by.items():
        es.sort(key=lambda e: (e["date"]))
        last = es[-1]
        age = (today - last["date"]).days
        cases = sorted({c for e in es for c in e.get("cases", [])})
        rows.append({"partner": p, "count": len(es), "last_date": last["date"], "last_direction": last["direction"],
                     "title": last["title"][:60], "age": age, "waiting": last["direction"] == SENT and age >= wait_days,
                     "cases": cases, "confirmed": bool(cases)})
    rows.sort(key=lambda r: (not r["confirmed"], not r["waiting"], -r["age"]))
    waiting, check = waiting_rows(rows), [r for r in rows if not r["confirmed"]]
    return step("n05", "ok", f"相手 {len(rows)}件・返信待ち（{wait_days}日以上）{len(waiting)}件・要確認 {len(check)}件",
                partners=len(rows), waiting=len(waiting), to_check=len(check),
                check_waiting=sum(r["waiting"] for r in check)), rows


def waiting_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["confirmed"] and r["waiting"]]


def summary_text(rows: list[dict], today: date, notes: list[str]) -> str:
    lines = [f"# 修繕の進み具合（{today.isoformat()}）", "", "※ 読むだけの要約。本番の記録には書いていません。", ""]
    lines += ["## 返信待ち", ""]
    lines += [f"- {r['partner']}：{r['last_date']:%m/%d}に送って{r['age']}日（{r['title']}）" for r in waiting_rows(rows)] or ["- なし"]
    for head, ok in (("## 相手ごとの直近", True), ("## 要確認（語の一致だけ。修繕でない物が混ざる）", False)):
        lines += ["", head, ""]
        group = [r for r in rows if r["confirmed"] is ok]
        for r in group:
            lines.append(f"- {r['partner']}：{r['count']}件・最後 {r['last_date']:%m/%d}（{r['last_direction']}）"
                         + ("・返事なし" if r["waiting"] else "")
                         + ("・物件の記録: " + "/".join(r["cases"]) if r["cases"] else ""))
        if not group:
            lines.append("- 該当なし")
    if notes:
        lines += ["", "## 読めなかった所"] + [f"- {n}" for n in notes]
    return "\n".join(lines) + "\n"


# ---------------- n06・n09 ----------------
def slack_messages(today: date, repair: list[dict], rows: list[dict], failed: bool, partial: bool = False,
                   wait_days: int = 3) -> list[tuple[str, str, str]]:
    """(チャンネル, 色, 本文) の一覧。#consult は返信待ちがある日だけ。"""
    if failed:
        return [("ops", "red", f"{TITLE}🔴止まった｜件:—｜次:置き場の確認\n\n"
                 f"{today:%m/%d} やり取りか修繕の記録が読めず、要約を出せませんでした（0件ではありません）。")]
    w = waiting_rows(rows)
    check = [r for r in rows if not r["confirmed"]]
    report = [f"{TITLE}{'🟡途中' if partial else '✅済'}｜件:—｜次:明日10:30", "",
              f"・修繕の連絡 {len(repair)}件（直近30日）",
              f"・返信待ち（{wait_days}日以上） {len(w)}社",
              f"・要確認（語の一致だけ） {len(check)}社、うち返事なし {sum(r['waiting'] for r in check)}社"]
    if partial:
        report += ["・読めないファイルあり（0件扱いにしていません）"]
    out = [("report", "yellow" if partial else "green", "\n".join(report))]
    if w:
        lines = [f"{TITLE}🙏頼む｜件:—｜次:催促するか決める", "", f"返信待ち {len(w)}社（{today:%m/%d}時点）", ""]
        lines += [f"・{r['partner']}：送って{r['age']}日" for r in w[:LIST_MAX]]
        if len(w) > LIST_MAX:
            lines.append(f"・ほか{len(w) - LIST_MAX}社")
        lines += ["", "次: 人判断のみ", "担当メモ: 115 は読むだけ（催促は送らない）", "橋渡し: チャットか音声で「115の返信待ち」"]
        out.append(("consult", "yellow", "\n".join(lines)))
    return out


def post_slack(channel: str, color: str, text: str) -> bool:
    cmd = [sys.executable, str(POSTER), "--channel", channel, "--agent", "115", "--signal", color,
           "--no-fb-footer", "--text", text]
    try:
        return subprocess.run(cmd, timeout=90, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def write_summary(text: str, messages: list, today: date, out_dir: Path, dry_run: bool) -> dict:
    drafts = "\n\n----\n\n".join(f"#{ch}\n{body}" for ch, _, body in messages)
    if SECRET_RE.search(text) or SECRET_RE.search(drafts):
        return step("n06", "failed", "要約に秘密らしい文字列 → 出さない")
    prefix = "dryrun_" if dry_run else ""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{prefix}{today:%Y%m%d}_summary.md").write_text(text, encoding="utf-8")
    (out_dir / f"{prefix}{today:%Y%m%d}_slack.txt").write_text(drafts + "\n", encoding="utf-8")
    return step("n06", "ok", "要約を output/ に残した（台帳・OneDrive には書かない）", chars=len(text))


def split_quiet(messages: list) -> tuple[list, list]:
    """(出す物, 記録だけにする物)。正常（green）の #report だけを記録に回す。判断・対応が要る物は落とさない。"""
    import jarvis_report_quiet_100 as quiet

    if quiet.should_post_115_normal():
        return messages, []
    keep = [m for m in messages if not (m[0] == "report" and m[1] == "green")]
    return keep, [m for m in messages if m not in keep]


def report(messages: list, today: date, state_dir: Path, dry_run: bool, post) -> dict:
    """n09。同じ日・同じチャンネルへは1回だけ。正常の #report は出さず記録に残す。"""
    if any(SECRET_RE.search(body) for _, _, body in messages):  # 出さない物も含め、秘密らしい物は失敗にする
        return step("n09", "failed", "本文に秘密らしい文字列 → 出さない", sent=0, channels=[])
    messages, quiet_logged = split_quiet(messages)
    if not messages:
        return step("n09", "ok", "正常のため Slack には出さない（output/ と実行記録に残した）",
                    sent=0, channels=[], quiet_logged=len(quiet_logged))
    names = "・".join("#" + ch for ch, _, _ in messages)
    if dry_run:
        return step("n09", "ok", f"試し: {names} の下書きを作った（送らない）", sent=0, channels=[],
                    quiet_logged=len(quiet_logged))
    if any(SECRET_RE.search(body) for _, _, body in messages):
        return step("n09", "failed", "本文に秘密らしい文字列 → 出さない", sent=0, channels=[])
    mark = state_dir / "posted.json"
    try:
        posted = json.loads(mark.read_text(encoding="utf-8"))
    except FileNotFoundError:
        posted = {}
    except (OSError, ValueError):
        return step("n09", "failed", "投稿済みの記録が読めない → 二重投稿を避けて出さない", sent=0, channels=[])
    done = posted.get(today.isoformat(), [])
    sent, failed = [], []
    for ch, color, body in messages:
        if ch in done:
            continue
        if post(ch, color, body):
            sent.append(ch)
            done = done + [ch]
            state_dir.mkdir(parents=True, exist_ok=True)
            mark.write_text(json.dumps({today.isoformat(): done}), encoding="utf-8")
        else:
            failed.append(ch)
    if failed:
        return step("n09", "failed", "Slack に出せなかった: " + "・".join("#" + c for c in failed), sent=len(sent), channels=sent,
                    quiet_logged=len(quiet_logged))
    note = "出した: " + "・".join("#" + c for c in sent) if sent else "今日は投稿済み（重ねて出さない）"
    return step("n09", "ok", note, sent=len(sent), channels=sent, quiet_logged=len(quiet_logged))


# ---------------- 終わり方・実行 ----------------
def finish(steps: list[dict]) -> str:
    if any(s["status"] == "failed" for s in steps):
        return "failed"
    if any(s["status"] in ("partial", "manual") for s in steps):
        return "partial"
    return "success"


def run(d: date, *, dry_run: bool, base: Path | None = None, state_dir: Path = DEFAULT_STATE, out_dir: Path = OUTPUT,
        decisions: Path = DECISIONS_COPY, days: int = 30, wait_days: int = 3, trigger: str = "manual",
        post=post_slack) -> dict:
    base = base_dir() if base is None else base
    run_id = now_jst().strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    steps = [start(d, trigger), load_standards(decisions)]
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
    partial = any(s["status"] == "partial" for s in (n02, n03))
    messages = slack_messages(d, repair, rows, unread, partial, wait_days)
    if unread:
        steps.append(step("n06", "skip", "要約を出さないので残さない"))
    else:
        notes = [s["note"] for s in (n02, n03) if s["status"] == "partial"]
        steps.append(write_summary(summary_text(rows, d, notes), messages, d, out_dir, dry_run))
    steps.append(step("n07", "ok", "人の確認は音声・チャット（定時は待たない）"))
    steps.append(step("n08", "skip", "記録への反映はしない（Slack と output/ だけ）"))
    steps.append(report(messages, d, state_dir, dry_run, post))
    steps.sort(key=lambda s: int(s["node"][1:]))
    sent = next(s for s in steps if s["node"] == "n09")["sent"]
    rec = {"run_id": run_id, "at": now_jst().isoformat(timespec="seconds"), "mode": "dry" if dry_run else "real",
           "trigger": trigger, "date": d.isoformat(), "days": days, "wait_days": wait_days, "steps": steps,
           "result": finish(steps), "writes": {"slack": sent, "gmail": 0, "onedrive": 0, "repo": 0}}
    runs = state_dir / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    body = json.dumps(rec, ensure_ascii=False, indent=2)
    (runs / f"{run_id}.json").write_text(body, encoding="utf-8")
    (state_dir / ("latest_dry.json" if dry_run else "latest.json")).write_text(body, encoding="utf-8")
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
                 f'<div class="c">{html.escape(u.get("note", ""))}</div></li>' for u in flow["unconfirmed"] if u["id"].startswith("U")) or "<li>なし</li>"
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
    r.add_argument("--days", type=int, default=30, help="さかのぼる日数")
    r.add_argument("--wait-days", type=int, default=3, help="返信待ちとみる日数")
    r.add_argument("--trigger", choices=("manual", "schedule"), default="manual")
    r.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    r.add_argument("--out-dir", type=Path, default=OUTPUT)
    v = sub.add_parser("review")
    v.add_argument("--out", type=Path, default=DEFAULT_STATE / "review")
    args = ap.parse_args(argv)
    if args.cmd == "review":
        print(write_review(args.out))
        return 0
    d = date.fromisoformat(args.date) if args.date else now_jst().date()
    rec = run(d, dry_run=args.dry_run, state_dir=args.state_dir, out_dir=args.out_dir, days=args.days, wait_days=args.wait_days,
              trigger=args.trigger)
    for s in rec["steps"]:
        print(f"{s['node']} [{s['status']}] {s['note']}")
    print(f"result={rec['result']} run_id={rec['run_id']} writes={rec['writes']}")
    return {"success": 0, "partial": 1, "failed": 2}[rec["result"]]


if __name__ == "__main__":
    sys.exit(main())

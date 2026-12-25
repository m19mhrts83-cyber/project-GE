#!/usr/bin/env python3
"""817 UIUX磨き係（運用・2026-12-25 松野さん決定）。AI は呼ばない。

  python3 scripts/jarvis_uiux_817.py morning                              # 朝の定時の実行記録を状態フォルダへ残す
  python3 scripts/jarvis_uiux_817.py size --screens N [--new-part]        # 大きい変更か（大きい物は提案で止める）
  python3 scripts/jarvis_uiux_817.py sunday-report [--date YYYY-MM-DD]    # 金曜に #report へ出す日曜分の本文（出さない）
  python3 scripts/jarvis_uiux_817.py run --dry-run [--date YYYY-MM-DD]    # 1日分の流れを書かずに通す
  python3 scripts/jarvis_uiux_817.py review [--out DIR]                   # 流れ図（HTML）

作り直さない物（読むだけ）:
  採点表と今日のテーマ … scripts/jarvis_uiux_week.py（today・trend・score）
  好み帳 … docs/AIエージェントチーム/800_俯瞰UI・投影更新室/uiux_taste.md
  判断ログの写し … apps/jarvis-dashboard/data/agentDecisions.json

このスクリプトは送信・Slack の読み書き・Web 検索・PR・マージ・採点表への書き込み・Supabase・
ログイン・お金・削除・定時の登録をしない。直し・PR・投稿は隊長ボット（Orca 定時）の仕事。
書くのは状態フォルダ ~/git-repos/.jarvis_state/817/ だけ（実行記録と金曜の報告の下書き）。

工程（flow.json と同じ番号）:
  n01 起動  n14 採用済み基準を読む  n13 #news  n11 週の初めの調べ  n12 提案の受け口  n02 今日のテーマ
  n03 大きい変更か  n04 工兵の直し  n05 点検・マージ  n06 採点し直し（見るだけ）  n07 金曜の報告の下書き
  n08 本人の指摘  n09 指摘の記録  n10 日曜の採点し直し
"""
from __future__ import annotations

import argparse
import copy
import html
import json
import re
import sys
from uuid import uuid4
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_uiux_week as week  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / "git-repos/.jarvis_state/817"
ROOM = REPO / "docs/AIエージェントチーム/800_俯瞰UI・投影更新室"
FLOW = ROOM / "817_UIUX磨き係/flow.json"
TASTE = ROOM / "uiux_taste.md"
DECISIONS_COPY = REPO / "apps/jarvis-dashboard/data/agentDecisions.json"
RULE_RE = re.compile(r"^- R800-\d+ \|")
SECRET_RE = re.compile(r"xox[bpa]-|sk-[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}|sb_secret_|-----BEGIN")


def now_jst() -> datetime:
    return datetime.now(JST)


def step(nid: str, status: str, note: str, **data) -> dict:
    """1工程の結果。status は ok／partial／skip／manual／failed。"""
    return {"node": nid, "status": status, "note": note, **data}


# ---------------- n01 ----------------
def start(d: date, trigger: str = "manual") -> dict:
    who = "朝9:00の定時" if trigger == "schedule" else "手で起動"
    return step("n01", "ok", f"{who}（{d.isoformat()}・{week.WEEKDAYS[d.weekday()]}曜）", trigger=trigger)


# ---------------- n03 の線（D3） ----------------
BIG_SCREENS = 3


def is_big(screens: int, new_part: bool) -> bool:
    """画面3枚以上か新しい部品を作るなら大きい変更（提案だけで止める）。"""
    return screens >= BIG_SCREENS or new_part


# ---------------- n14 ----------------
def load_standards(taste: Path = TASTE, decisions: Path = DECISIONS_COPY) -> dict:
    """好み帳の確定ルールと判断ログの写しを数える。読めない時は 0 件（基準なし）にしない。"""
    try:
        rules = sum(1 for ln in taste.read_text(encoding="utf-8").splitlines() if RULE_RE.match(ln))
    except OSError as e:
        return step("n14", "partial", f"好み帳が読めない（{type(e).__name__}）→ 基準なしとは扱わない", rules=None, decisions=None)
    try:
        d = json.loads(decisions.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return step("n14", "partial", f"好み帳の確定ルール {rules}件。判断ログの写しが読めない（{type(e).__name__}）→ 0件とは扱わない",
                    rules=rules, decisions=None)
    if d.get("status") != "ok":
        return step("n14", "partial", f"好み帳の確定ルール {rules}件。判断ログの写しが読取失敗の印（{d.get('status')}）→ 0件とは扱わない",
                    rules=rules, decisions=None)
    n = len([r for r in d.get("by_agent", {}).get("817", []) if isinstance(r, dict)])
    return step("n14", "ok", f"好み帳の確定ルール {rules}件・判断ログ（817）{n}件。どちらも読むだけ", rules=rules, decisions=n)


# ---------------- n13・n11・n12 ----------------
def news_step(d: date) -> dict:
    if d.weekday() != 0:
        return step("n13", "skip", "月曜だけの工程")
    return step("n13", "skip", "ここでは Slack を読まない。隊長が orca slack read で読む（:+1: の重みは保留 U5）")


def research_step(d: date) -> dict:
    if d.weekday() != 0:
        return step("n11", "skip", "月曜だけの工程")
    return step("n11", "skip", "ここでは Web 検索しない（15分・3〜5件の枠は隊長が守る）")


def proposals_step() -> dict:
    return step("n12", "skip", "提案は Orca の札「UIUX提案」。隊長が朝に読む（ここでは読めない・0件とも扱わない）", proposals=None)


# ---------------- n02 ----------------
def pick_theme(d: date, data: dict, repo: Path = REPO) -> dict:
    try:
        res = week.today_theme(d, data, repo)
    except (KeyError, SystemExit, OSError) as e:
        return step("n02", "failed", f"今日のテーマを出せない（{type(e).__name__}）→ 基準なしにせず止めて報告")
    if res["mode"] == "rescore":
        return step("n02", "ok", "日曜＝3アプリの採点し直しの日（n10 へ）", mode="rescore", app=None, theme=None, candidates=0)
    theme = res.get("theme")
    if not theme:
        return step("n02", "partial", f"{res['app']} の候補が出ない（採点表の改善ポイントもページも無い）→ 報告して終わる",
                    mode="improve", app=res["app"], theme=None, candidates=0)
    return step("n02", "ok", f"{res['app']}・{_theme_label(theme)}（候補 {len(res['candidates'])}件の先頭）",
                mode="improve", app=res["app"], theme=theme, candidates=len(res["candidates"]))


def _theme_label(theme: dict) -> str:
    if theme.get("type") == "page":
        return f"磨き直し候補のページ {theme.get('page')}"
    return "テーマ " + str(theme.get("axis") or theme.get("page") or theme.get("type"))


# ---------------- n03〜n05・n08・n09（人・工兵・PR は動かさない） ----------------
def manual_steps(n02: dict) -> list[dict]:
    big = (f"画面{BIG_SCREENS}枚以上か新しい部品なら大きい（提案だけで止める）。隊長がテーマを決めて size で判定"
           if n02.get("theme") else "テーマが無いので判定しない")
    return [
        step("n03", "ok" if n02.get("theme") else "skip", big),
        step("n04", "skip", "工兵の直し・PR・前後の画面はこのスクリプトでは作らない（隊長の仕事）"),
        step("n05", "skip", "点検・マージはこのスクリプトでは行わない（隊長の仕事）"),
        step("n08", "skip", "松野さんの指摘待ち（人）"),
        step("n09", "skip", "log-fix は DB に書くのでここでは呼ばない"),
    ]


# ---------------- n06・n10 ----------------
def rescore_view(n02: dict, data: dict, d: date, repo: Path = REPO) -> tuple[dict, dict]:
    """採点を「やるとしたら」の形で見る。採点表のコピーで試すだけで保存しない。"""
    try:
        rows = week.trend(data)
    except (KeyError, SystemExit, ValueError) as e:
        return (step("n06", "failed", f"点数の推移が読めない（{type(e).__name__}）→ 0点とは扱わない"),
                step("n10", "failed", "推移が読めない"))
    last = rows[-1] if rows else None
    if not last:
        return (step("n06", "partial", "採点表に評価が1件も無い"), step("n10", "partial", "評価が無い"))
    trial_ok, would = None, None
    theme = n02.get("theme") or {}
    axis = theme.get("axis")
    if n02.get("mode") == "improve" and axis and n02.get("app"):
        scratch = copy.deepcopy(data)
        prev = week.latest_eval(scratch)["scores"].get(n02["app"], {})
        w, j = prev.get("world", {}).get(axis), prev.get("japan", {}).get(axis)
        would = (f"python scripts/jarvis_uiux_week.py score --app {n02['app']} --axis {axis} "
                 f"--world <直した後の点> --japan <直した後の点> --note '<理由>' --date {d.isoformat()}")
        try:  # 今の点のまま入れて、コピーの上で通るかだけ確かめる
            if w is not None and j is not None:
                week.score(scratch, n02["app"], axis, w, j, "試運転（保存しない）", d.isoformat(), repo=repo)
                trial_ok = True
        except SystemExit as e:
            trial_ok = False
            would += f"  # コピーで試すと失敗: {e}"
    st = "ok" if trial_ok in (True, None) else "partial"
    n06 = step("n06", st, "採点表は読むだけ（保存なし）。直した後に本番の隊長が下の score を実行する"
               if would else "今日は採点の対象テーマなし", would_run=would, copy_trial_ok=trial_ok,
               latest_date=last["date"], average=last["average"])
    if n02.get("mode") == "rescore":
        n10 = step("n10", "ok", f"日曜の採点し直しの見るだけ。最新 {last['date']}・平均 日本{last['average']['japan']}／世界{last['average']['world']}",
                   table=week.trend_table(rows[-5:]))
    else:
        n10 = step("n10", "skip", "日曜だけの工程")
    return n06, n10


# ---------------- n07 ----------------
def report_draft(d: date, data: dict, n02: dict, standards: dict) -> tuple[dict, str]:
    """金曜の報告の下書き。送らない・投稿しない。"""
    try:
        rows = week.trend(data)
    except (KeyError, SystemExit, ValueError) as e:
        return step("n07", "failed", f"下書きに推移が要るが読めない（{type(e).__name__}）"), ""
    lines = [f"【UIUX磨き 週報の下書き（試運転・{d.isoformat()}）】", "※ 送っていません", ""]
    if rows:
        lines += ["点数の推移（日本/世界・100点換算）", week.trend_table(rows[-4:]), ""]
    theme = n02.get("theme")
    lines.append("今日の候補: " + (f"{n02.get('app')}・{_theme_label(theme)}" if theme else "なし"))
    lines.append("参考にした事例・取り入れたニュース: 試運転では調べていない（n11・n13 は本番だけ）")
    if standards.get("rules") is None or standards.get("decisions") is None:
        lines.append("※ 好み帳・判断ログの一部が読めなかった")
    text = "\n".join(lines)
    if SECRET_RE.search(text):
        return step("n07", "failed", "下書きに秘密らしい文字列 → 出さない"), ""
    return step("n07", "ok", "下書きを作った（送信・投稿はしない。日曜分は sunday-report で金曜12:00に #report へ）",
                chars=len(text), sent=0), text


# ---------------- 日曜分（D4: 金曜12:00にまとめて #report） ----------------
def sunday_report(d: date, data: dict) -> str:
    """d 以前の直近の日曜の採点し直しを、#report に出す本文にする。無い・古い時は「無し」と書き、0点にしない。"""
    sunday = d - timedelta(days=(d.weekday() + 1) % 7)
    rows = week.trend(data)
    now = [r for r in rows if r["date"] == sunday.isoformat()]
    head = "【817 UIUX磨き：画面の使いやすさを毎日直す】"
    if not now:
        return f"{head}🟡途中｜件:—｜次:日曜の採点\n\n日曜（{sunday:%m/%d}）の採点し直しの記録がありません。"
    cur = now[-1]["average"]
    prev = [r for r in rows if r["date"] < sunday.isoformat()]
    lines = [f"{head}✅済｜件:—｜次:来週の日曜", "", f"日曜（{sunday:%m/%d}）の採点し直し（平均・100点換算）"]
    for key, label in (("japan", "日本"), ("world", "世界")):
        before = prev[-1]["average"][key] if prev else None
        lines.append(f"・{label} " + (f"{before} → {cur[key]}" if before is not None else f"{cur[key]}"))
    return "\n".join(lines)


# ---------------- 終わり方・実行 ----------------
def finish(steps: list[dict]) -> str:
    if any(s["status"] == "failed" for s in steps):
        return "failed"
    if any(s["status"] in ("partial", "manual") for s in steps):
        return "partial"
    return "success"


def run(d: date, *, dry_run: bool, state_dir: Path = DEFAULT_STATE, scorecard: Path = week.SCORECARD,
        repo: Path = REPO, taste: Path = TASTE, decisions: Path = DECISIONS_COPY, write: bool = True,
        trigger: str = "manual") -> dict:
    if not dry_run:
        raise SystemExit("run は --dry-run だけ（直し・PR・投稿は隊長がする。朝の記録は morning）")
    run_id = now_jst().strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    steps = [start(d, trigger)]
    standards = load_standards(taste, decisions)
    steps.append(standards)
    steps += [news_step(d), research_step(d), proposals_step()]
    draft = ""
    try:
        data = week.load(scorecard)
    except (OSError, ValueError) as e:
        steps.append(step("n02", "failed", f"採点表が読めない（{type(e).__name__}）→ 基準なしにせず止めて報告"))
        n02 = {}
    else:
        n02 = pick_theme(d, data, repo)
        steps.append(n02)
        steps += manual_steps(n02)
        n06, n10 = rescore_view(n02, data, d, repo)
        steps += [n06, n10]
        n07, draft = report_draft(d, data, n02, standards)
        steps.append(n07)
    steps.sort(key=lambda s: int(s["node"][1:]))
    rec = {"run_id": run_id, "at": now_jst().isoformat(timespec="seconds"),
           "mode": "morning" if trigger == "schedule" else "dry", "trigger": trigger, "date": d.isoformat(),
           "steps": steps, "result": finish(steps),
           "writes": {"slack": 0, "supabase": 0, "scorecard": 0, "repo": 0, "pr": 0, "network": 0}}
    if write:
        out = state_dir / "runs"
        out.mkdir(parents=True, exist_ok=True)
        body = json.dumps(rec, ensure_ascii=False, indent=2)
        (out / f"{run_id}.json").write_text(body, encoding="utf-8")
        (state_dir / "latest.json").write_text(body, encoding="utf-8")
        if draft:
            (state_dir / "report_draft.txt").write_text(draft + "\n", encoding="utf-8")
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
    edges = "".join(
        f'<li>{num[e["from"]]} → {num[e["to"]]} {html.escape(e.get("condition", ""))}'
        f'（{html.escape(e.get("kind", ""))}）</li>' for e in flow["edges"])
    qs = "".join(f'<li><b>{html.escape(u["id"])}</b> {html.escape(u["item"])}'
                 f'<div class="c">{html.escape(u.get("note", ""))}</div></li>' for u in flow["unconfirmed"]) or "<li>なし</li>"
    return f"""<!doctype html><meta charset="utf-8"><title>817 UIUX磨き係 流れ図（未決=赤・仮置き=黄）</title>
<style>body{{font-family:-apple-system,sans-serif;max-width:760px;margin:16px auto;padding:0 12px}}
.n{{border:2px solid;border-radius:8px;padding:8px 10px;margin:8px 0}}.s{{font-size:12px;color:#444}}.c{{font-size:12px;color:#222}}
.k span{{display:inline-block;padding:2px 8px;border-radius:6px;margin-right:6px}}li{{margin:4px 0}}</style>
<h1>817 UIUX磨き係</h1><p>{html.escape(flow["title"])}（{html.escape(flow["version"])}）</p>
<p class="k"><span style="background:{COLORS['未決'][0]}">未決</span><span style="background:{COLORS['仮置き'][0]}">仮置き</span>
<span style="background:{COLORS['確定'][0]}">確定</span></p>
{''.join(cards)}<h2>つながり（番号は工程番号）</h2><ul>{edges}</ul><h2>人に聞くこと</h2><ul>{qs}</ul>"""


def write_review(out: Path, flow_path: Path = FLOW) -> Path:
    flow = json.loads(flow_path.read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    p = out / "flow-817.html"
    p.write_text(review_html(flow), encoding="utf-8")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--date", default=None, help="YYYY-MM-DD（既定は今日・JST）")
    r.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    mo = sub.add_parser("morning")
    mo.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    z = sub.add_parser("size")
    z.add_argument("--screens", type=int, required=True)
    z.add_argument("--new-part", action="store_true")
    sr = sub.add_parser("sunday-report")
    sr.add_argument("--date", default=None)
    v = sub.add_parser("review")
    v.add_argument("--out", type=Path, default=DEFAULT_STATE / "review")
    args = ap.parse_args(argv)
    if args.cmd == "review":
        print(write_review(args.out))
        return 0
    if args.cmd == "size":
        print("big（提案だけで止める）" if is_big(args.screens, args.new_part) else "small（直して PR）")
        return 0
    d = date.fromisoformat(args.date) if getattr(args, "date", None) else now_jst().date()
    if args.cmd == "sunday-report":
        print(sunday_report(d, week.load(week.SCORECARD)))
        return 0
    if args.cmd == "morning":
        rec = run(d, dry_run=True, state_dir=args.state_dir, trigger="schedule")
    else:
        rec = run(d, dry_run=args.dry_run, state_dir=args.state_dir)
    for s in rec["steps"]:
        print(f"{s['node']} [{s['status']}] {s['note']}")
    print(f"result={rec['result']} run_id={rec['run_id']} writes={rec['writes']}")
    return {"success": 0, "partial": 1, "failed": 2}[rec["result"]]


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""業者開拓の日報（アイテム524）— S2 売買の業者・S9 管理会社の「送った先・返事・電話・持ち越し」を1枚に。

読むだけ。台帳（Supabase 正本 or YAML）・印の記録表・見守りの state を読み、HTML → PDF にする。
送信も台帳の書き換えもしない（送り手は番頭さんのまま）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_daily_report.py --no-pdf      # 集計だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_daily_report.py              # PDF まで
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_daily_report.py --post       # #report へ（本文5行＋PDF）

出力: ~/.jarvis_reports/vendor_outreach_daily/YYYY-MM-DD.{html,pdf,txt}（社名入り。リポには入れない）
"""
from __future__ import annotations

import argparse
import html
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

JST = ZoneInfo("Asia/Tokyo")
OUT_DIR = Path(os.environ.get("JARVIS_VENDOR_DAILY_OUT") or (Path.home() / ".jarvis_reports" / "vendor_outreach_daily"))
CHROME = os.environ.get("JARVIS_CHROME") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SLACK_POST = REPO / "scripts" / "jarvis_slack_webhook_post.py"
STATE_PATH = REPO / ".jarvis_state" / "vendor_outreach_stall.json"
# 別 worktree から動かした時は、本線の checkout（launchd が動く所）の state を読む
if not STATE_PATH.is_file():
    STATE_PATH = Path.home() / "git-repos" / ".jarvis_state" / "vendor_outreach_stall.json"

# S2 は全担当合計で1営業日最大6社（2026-12-16 松野さん。ノルマではなく上限の目安）
S2_LINE = int(os.environ.get("JARVIS_VENDOR_S2_DAILY_LINE") or 6)
# S9 は週5社ほど（変えない）
S9_WEEK_LINE = int(os.environ.get("JARVIS_VENDOR_S9_WEEK_LINE") or 5)

LANES = ("s2", "s9")
LANE_LABEL = {"s2": "S2 売買の業者", "s9": "S9 管理会社"}
LANE_KIND = {"s2": "re", "s9": "mgmt"}
CHANNEL_JA = {"email": "メール", "web_form": "フォーム", "phone": "電話", "line": "LINE"}
HELD_SHOW = 8  # 保留は数百社になりうるので PDF には先頭だけ
SENT_STATUSES = frozenset({"contacted", "replied"})
OPEN_STATUSES = frozenset({"pending", "discovered", ""})


# ---------------------------------------------------------------- 読み取り
def _d(raw: Any) -> date | None:
    try:
        return date.fromisoformat(str(raw or "")[:10])
    except ValueError:
        return None


def load_ledger(lane: str) -> list[dict[str, Any]]:
    """S2/S9 の会社一覧（既存の台帳モジュールの load_list をそのまま使う。読むだけ）。"""
    if lane == "s2":
        from jarvis_kurashift_vendor_list import load_list
    else:
        from jarvis_kurashift_mgmt_vendor_list import load_list
    return [v for v in (load_list().get("vendors") or []) if isinstance(v, dict)]


def load_marks(since: date) -> list[dict[str, Any]]:
    """kurashift_vendor_marks（印の記録）。DB 正本でなければ空。読めない時は空＋理由を返さず呼び側で表示。"""
    from jarvis_vendor_ledger_store import client, db_enabled

    if not db_enabled():
        return []
    res = (
        client()
        .table("kurashift_vendor_marks")
        .select("vendor_id,list,status,note,marked_at,source")
        .gte("marked_at", since.isoformat())
        .order("marked_at")
        .execute()
    )
    return list(res.data or [])


def load_stall_state() -> dict[str, Any]:
    """516 の見守り state（渡し済み・保留の記録）。読むだけ。"""
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# ---------------------------------------------------------------- 集計
def sent_rows(vendors: list[dict[str, Any]], lane: str, start: date, end: date) -> list[dict[str, Any]]:
    """contacted_at が [start, end] の社（送信済み）。"""
    out = []
    for v in vendors:
        if str(v.get("status") or "") not in SENT_STATUSES and not v.get("contacted_at"):
            continue
        d = _d(v.get("contacted_at"))
        if d and start <= d <= end:
            out.append(
                {
                    "lane": lane,
                    "name": str(v.get("name") or v.get("id") or ""),
                    "sent": d.isoformat(),
                    "channel": CHANNEL_JA.get(str(v.get("channel") or ""), str(v.get("channel") or "")),
                    "status": str(v.get("status") or ""),
                    "source": str(v.get("source") or ""),
                }
            )
    out.sort(key=lambda r: (r["sent"], r["name"]))
    return out


def unsent_breakdown(
    vendors: list[dict[str, Any]], lane: str, state: dict[str, Any], *, now: datetime | None = None
) -> dict[str, Any]:
    """未送信の残りと「送られていない理由」を3つに分ける。

    渡し済み・送信待ち: 送り手へ渡したが印が無い（猶予中）
    保留: 渡して猶予を過ぎても印が無い（送り手が社ごとの理由を書く前提）
    未着手: まだ送り手に渡していない
    """
    now = now or datetime.now(JST)
    open_v = [v for v in vendors if str(v.get("status") or "") in OPEN_STATUSES]
    lst = ((state.get("lanes") or {}).get(lane) or {}) if isinstance(state, dict) else {}
    held: set[str] = set()
    offered: set[str] = set()
    try:
        import jarvis_vendor_outreach_stall_runner as runner  # 既存の部品を使い回す（読むだけ）

        held = runner.held_ids(lst)
        offered = set(runner.no_reoffer_ids(lst)) | set((lst.get("offers") or {}).keys())
    except Exception as e:  # noqa: BLE001
        print(f"# stall state 読めず（理由の内訳は縮退）: {e}", file=sys.stderr)
    pending_wait, held_rows, fresh = [], [], 0
    for v in open_v:
        vid = str(v.get("id") or "")
        name = str(v.get("name") or vid)
        if vid in held:
            note = str(v.get("notes") or "").split(" | ")[-1].strip()
            held_rows.append({"name": name, "reason": note[:60] or "理由の記載なし（送り手が書く前提）"})
        elif vid in offered:
            pending_wait.append({"name": name})
        else:
            fresh += 1
    return {
        "open_total": len(open_v),
        "waiting_send": pending_wait,
        "held": held_rows,
        "not_started": fresh,
        "state_ok": bool(lst),
    }


def carryover(vendors: list[dict[str, Any]], marks: list[dict[str, Any]], lane: str, today: date) -> list[dict[str, Any]]:
    """持ち越し＝返事あり・対応待ち（status=replied）。返事の種類の列は台帳に無いので last_result／印の note を出す。"""
    by_id = {str(v.get("id")): v for v in vendors}
    last_note: dict[str, str] = {}
    for m in marks:
        if m.get("list") == LANE_KIND[lane] and str(m.get("status") or "") == "replied":
            last_note[str(m.get("vendor_id"))] = str(m.get("note") or "")
    out = []
    for v in vendors:
        if str(v.get("status") or "") != "replied":
            continue
        rd = _d(v.get("replied_at")) or _d(v.get("contacted_at"))
        vid = str(v.get("id"))
        out.append(
            {
                "lane": lane,
                "name": str(v.get("name") or vid),
                "replied": rd.isoformat() if rd else "",
                "age": (today - rd).days if rd else None,
                "kind": str(v.get("last_result") or "") or "（種類の列なし）",
                "note": (last_note.get(vid) or str(by_id[vid].get("notes") or "").split(" | ")[-1])[:70],
            }
        )
    out.sort(key=lambda r: r["replied"] or "9999")
    return out


def business_days_sent(rows: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        out[r["sent"]] = out.get(r["sent"], 0) + 1
    return out


def prev_business_day(d: date) -> date:
    p = d - timedelta(days=1)
    while p.weekday() >= 5:
        p -= timedelta(days=1)
    return p


def build_report(today: date, *, ledgers: dict[str, list[dict[str, Any]]], marks: list[dict[str, Any]],
                 state: dict[str, Any], marks_note: str = "") -> dict[str, Any]:
    yday = prev_business_day(today)
    week_start = today - timedelta(days=today.weekday())
    rep: dict[str, Any] = {"date": today.isoformat(), "yesterday": yday.isoformat(),
                           "week_start": week_start.isoformat(), "marks_note": marks_note, "lanes": {}}
    for lane in LANES:
        vendors = ledgers[lane]
        week = sent_rows(vendors, lane, week_start, today)
        per_day = business_days_sent(week)
        y_n = per_day.get(yday.isoformat(), 0)
        t_n = per_day.get(today.isoformat(), 0)
        rep["lanes"][lane] = {
            "label": LANE_LABEL[lane],
            "yesterday_n": y_n,
            "today_n": t_n,
            "week_n": len(week),
            "per_day": per_day,
            "line": S2_LINE if lane == "s2" else None,
            "week_line": S9_WEEK_LINE if lane == "s9" else None,
            "sent": [r for r in week if r["sent"] in (yday.isoformat(), today.isoformat())],
            "week_sent": week,
            "unsent": unsent_breakdown(vendors, lane, state),
            "carry": carryover(vendors, marks, lane, today),
            "total": len(vendors),
        }
    return rep


# ---------------------------------------------------------------- 表示
def line_judgement(lane_rep: dict[str, Any]) -> str:
    line = lane_rep.get("line")
    if line:
        n = max(lane_rep["yesterday_n"], lane_rep["today_n"])
        return f"{lane_rep['yesterday_n']}社 / 上限の目安{line}社" + ("（目安を超過）" if n > line else "")
    wl = lane_rep.get("week_line")
    return f"今週{lane_rep['week_n']}社 / 週{wl}社ほど"


def slack_text(rep: dict[str, Any]) -> str:
    """#report 本文（5行まで）。社名は入れない。"""
    s2, s9 = rep["lanes"]["s2"], rep["lanes"]["s9"]
    carry = len(s2["carry"]) + len(s9["carry"])
    held = len(s2["unsent"]["held"]) + len(s9["unsent"]["held"])
    return "\n".join(
        [
            f"[524 業者開拓 日報] {rep['date']}（詳細はPDF）",
            f"・S2 前営業日 {s2['yesterday_n']}社／本日 {s2['today_n']}社（上限の目安{S2_LINE}社）・今週 {s2['week_n']}社",
            f"・S9 前営業日 {s9['yesterday_n']}社／本日 {s9['today_n']}社・今週 {s9['week_n']}社（週{S9_WEEK_LINE}社ほど）",
            f"・未送信の残り S2 {s2['unsent']['open_total']}社／S9 {s9['unsent']['open_total']}社（保留 {held}社）",
            f"・持ち越し（返事あり・対応待ち）{carry}社／電話の記録は未整備",
        ]
    )


CSS = """
body{font-family:-apple-system,'Hiragino Sans','Noto Sans JP',sans-serif;font-size:15px;margin:18px;color:#111}
h1{font-size:21px;margin:0 0 4px}h2{font-size:17px;margin:18px 0 6px;border-left:6px solid #2563eb;padding-left:8px}
.sub{color:#555;font-size:13px;margin-bottom:8px}
table{border-collapse:collapse;width:100%;margin:4px 0 8px}th,td{border:1px solid #bbb;padding:5px 7px;text-align:left;vertical-align:top}
th{background:#eef2fb;font-size:13px}.num{text-align:right}.muted{color:#777}.warn{color:#b45309;font-weight:600}
.box{background:#f6f7f9;border:1px solid #ccc;padding:6px 9px;margin:6px 0}
"""


def _t(rows: list[list[str]], head: list[str]) -> str:
    if not rows:
        return "<p class='muted'>なし</p>"
    h = "".join(f"<th>{html.escape(c)}</th>" for c in head)
    b = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{h}</tr>{b}</table>"


def render_html(rep: dict[str, Any]) -> str:
    p = [f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>",
         f"<h1>業者開拓 日報 {rep['date']}</h1>",
         f"<div class='sub'>前営業日 {rep['yesterday']}／今週 {rep['week_start']}〜。読むだけの集計（送信・台帳書換なし）。送り手は番頭さん。</div>"]
    summ = [[LANE_LABEL[l], rep["lanes"][l]["yesterday_n"], rep["lanes"][l]["today_n"], rep["lanes"][l]["week_n"],
             line_judgement(rep["lanes"][l]), rep["lanes"][l]["unsent"]["open_total"], len(rep["lanes"][l]["carry"])]
            for l in LANES]
    p.append("<h2>1. 実送信（6社の線との比べ）</h2>")
    p.append(_t(summ, ["レーン", "前営業日", "本日", "今週", "線との比べ", "未送信の残り", "持ち越し"]))
    p.append("<div class='sub'>S2 の6社は「全担当合計で1営業日の最大」でノルマではない（12/16〜）。S9 は週5社ほどのまま。</div>")
    rows = [[r["sent"], LANE_LABEL[r["lane"]], r["name"], r["channel"], r["source"] or "-"]
            for l in LANES for r in rep["lanes"][l]["sent"]]
    p.append("<h3>送った先（前営業日・本日）</h3>")
    p.append(_t(rows, ["送った日", "レーン", "社名", "経路", "出どころ"]))

    p.append("<h2>2. 未送信の理由</h2>")
    for l in LANES:
        u = rep["lanes"][l]["unsent"]
        p.append(f"<div class='box'><b>{LANE_LABEL[l]}</b>：残り {u['open_total']}社 ＝ 送信待ち（渡し済み・印なし）{len(u['waiting_send'])}社"
                 f" ／ 保留 {len(u['held'])}社 ／ 未着手（まだ渡していない）{u['not_started']}社"
                 + ("" if u["state_ok"] else "<br><span class='warn'>※見守りの記録が読めず、渡し済み・保留は分けられていません</span>") + "</div>")
        if u["held"]:
            shown = u["held"][:HELD_SHOW]
            p.append(_t([[h["name"], h["reason"]] for h in shown], ["保留の社（先頭のみ）", "台帳の最終メモ（送り手の理由は未整備）"]))
            if len(u["held"]) > len(shown):
                p.append(f"<div class='sub'>ほか {len(u['held']) - len(shown)}社（一覧はスクリプトの --json）</div>")

    p.append("<h2>3. メール・電話の反響</h2>")
    p.append("<h3>メール・フォームの返事</h3>")
    rep_rows = [[c["replied"], LANE_LABEL[c["lane"]], c["name"], c["kind"]] for l in LANES for c in rep["lanes"][l]["carry"]
                if c["age"] is not None and c["age"] <= 7]
    p.append(_t(rep_rows, ["返事の日", "レーン", "社名", "種類（台帳の最終結果）"]))
    if rep.get("marks_note"):
        p.append(f"<div class='sub warn'>{html.escape(rep['marks_note'])}</div>")
    p.append("<h3>電話</h3><div class='box warn'>電話の記録は未整備（記録する場所がまだありません）。第2段で「日時・着信/発信・社名・次に誰が何をする」の3点メモを置く予定。</div>")

    p.append("<h2>4. 対応の持ち越し（返事あり・対応待ち）</h2>")
    c_rows = [[c["replied"], f"{c['age']}日" if c["age"] is not None else "-", LANE_LABEL[c["lane"]], c["name"], c["kind"], c["note"]]
              for l in LANES for c in rep["lanes"][l]["carry"]]
    p.append(_t(c_rows, ["返事の日", "経過", "レーン", "社名", "種類", "直近のメモ"]))
    p.append("</body></html>")
    return "\n".join(p)


# ---------------------------------------------------------------- 出力・投稿
def make_pdf(html_path: Path, pdf_path: Path) -> bool:
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
           f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except Exception as e:  # noqa: BLE001
        print(f"# Chrome 実行失敗: {e}", file=sys.stderr)
        return False
    return r.returncode == 0 and pdf_path.is_file() and pdf_path.stat().st_size > 0


def _slack_api(token: str, method: str, params: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(
        f"https://slack.com/api/{method}", data=urllib.parse.urlencode(params).encode(),
        headers={"Authorization": f"Bearer {token}"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def upload_pdf(pdf: Path, text: str, channel_id: str, token: str) -> tuple[bool, str]:
    """Slack の新しいファイル投稿（getUploadURLExternal → PUT → completeUploadExternal）。"""
    try:
        data = pdf.read_bytes()
        g = _slack_api(token, "files.getUploadURLExternal", {"filename": pdf.name, "length": str(len(data))})
        if not g.get("ok"):
            return False, str(g.get("error"))
        boundary = uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{pdf.name}\"\r\n"
                "Content-Type: application/pdf\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(g["upload_url"], data=body, method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        urllib.request.urlopen(req, timeout=60).read()
        c = _slack_api(token, "files.completeUploadExternal", {
            "files": json.dumps([{"id": g["file_id"], "title": pdf.name}]),
            "channel_id": channel_id, "initial_comment": text})
        return bool(c.get("ok")), str(c.get("error") or "")
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def post_report(text: str, pdf: Path | None, *, dry_run: bool) -> int:
    token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
    cid = ""
    try:
        import yaml

        cfg = yaml.safe_load((REPO / "config" / "slack_ai_team_hub.yaml").read_text(encoding="utf-8")) or {}
        cid = str(((cfg.get("channels") or {}).get("report") or {}).get("id") or "")
    except Exception:  # noqa: BLE001
        pass
    if dry_run:
        print(f"# dry-run #report（PDF添付={'あり' if pdf else 'なし'} / bot token={'あり' if token else 'なし'}）\n{text}")
        return 0
    if pdf and token and cid:
        ok, err = upload_pdf(pdf, text, cid, token)
        if ok:
            print("📎 #report へ PDF 付きで投稿")
            return 0
        print(f"# PDF 添付に失敗（{err}）。本文だけ Webhook で出す", file=sys.stderr)
    note = "" if pdf is None else "\n（PDFはMacの ~/.jarvis_reports/vendor_outreach_daily/ にあります）"
    r = subprocess.run([sys.executable, str(SLACK_POST), "--channel", "report", "--text", text + note,
                        "--agent", "524", "--no-fb-footer", "--signal", "off", "--allow-duplicate"],
                       cwd=str(REPO), env=os.environ.copy(), capture_output=True, text=True)
    print((r.stdout or "").rstrip())
    return r.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="基準日 YYYY-MM-DD（既定: 今日 JST）")
    ap.add_argument("--no-pdf", action="store_true", help="HTML までで止める")
    ap.add_argument("--post", action="store_true", help="#report へ投稿（既定は投稿しない）")
    ap.add_argument("--dry-run", action="store_true", help="--post の送り先・本文だけ表示")
    ap.add_argument("--json", action="store_true", help="集計 JSON を stdout（社名入り）")
    args = ap.parse_args()

    today = date.fromisoformat(args.date) if args.date else datetime.now(JST).date()
    ledgers = {l: load_ledger(l) for l in LANES}
    marks_note = ""
    try:
        marks = load_marks(today - timedelta(days=14))
    except Exception as e:  # noqa: BLE001
        marks, marks_note = [], f"印の記録表を読めませんでした（{type(e).__name__}）。台帳の値だけで集計しています。"
    rep = build_report(today, ledgers=ledgers, marks=marks, state=load_stall_state(), marks_note=marks_note)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    html_path, pdf_path = OUT_DIR / f"{today.isoformat()}.html", OUT_DIR / f"{today.isoformat()}.pdf"
    html_path.write_text(render_html(rep), encoding="utf-8")
    print(f"📄 {html_path}")
    pdf: Path | None = None
    if not args.no_pdf:
        if make_pdf(html_path, pdf_path):
            pdf = pdf_path
            print(f"📄 {pdf_path}")
        else:
            print("# PDF 化に失敗（Chrome）", file=sys.stderr)
    txt_path = OUT_DIR / f"{today.isoformat()}.txt"
    txt_path.write_text(slack_text(rep), encoding="utf-8")
    print(f"📄 {txt_path}")
    print(slack_text(rep))
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    if args.post or args.dry_run:
        return post_report(slack_text(rep), pdf, dry_run=args.dry_run or not args.post)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

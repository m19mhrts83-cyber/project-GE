#!/usr/bin/env python3
"""業者開拓の日報（アイテム524）— S2 売買の業者・S9 管理会社の「送った先・返事・電話・持ち越し」を1枚に。

読むだけ。台帳（Supabase 正本 or YAML）・印の記録表・見守りの state を読み、HTML → PDF にする。
送信も台帳の書き換えもしない（送り手は番頭さんのまま）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_daily_report.py --no-pdf      # 集計だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_daily_report.py              # PDF まで
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_daily_report.py --post       # #report へ（本文5行＋PDF）

出力: ~/.jarvis_reports/vendor_outreach_daily/YYYY-MM-DD.{html,pdf,txt}（社名入り。リポには入れない）
      同じ所に carry_YYYY-MM-DD.json（持ち越しの社の id だけ。翌日の新規／継続／解消を数える控え）

冒頭の「0. まとめ」: 持ち越しの新規／継続／解消と、だれ待ち（相手・AI作業・本人判断・長期停滞）の内訳と次の一手、
S2 の残りの見通し（1日6社なら何日か）。送信は日ごとに 送信／束未着／休み（S9 の土日）／失敗（skip の理由別）／
台帳未反映 に書き分け、送信0の日は理由を出す（12/27 松野さんの通話からの要望）。

土日（2026-12-29 松野さん）: S2 は土日も送る。S2 の土日は送る日として扱い、送信0なら止まりの疑いとして書く。
「前日」「見通し」も土日を含めて数える。S9 は従来どおり平日だけ送る日で、土日は「休み（S9 は平日のみ）」。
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

# S2 は全担当合計で1日最大6社（2026-12-16 松野さん。ノルマではなく上限の目安。12/29〜 土日も送る）
S2_LINE = int(os.environ.get("JARVIS_VENDOR_S2_DAILY_LINE") or 6)
# S9 は週5社ほど（変えない）
S9_WEEK_LINE = int(os.environ.get("JARVIS_VENDOR_S9_WEEK_LINE") or 5)

LANES = ("s2", "s9")
# 土日も送るレーン（2026-12-29 松野さん）。ここに無いレーン（S9）は平日だけ送る日
EVERY_DAY_LANES = frozenset({"s2"})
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


MAIL_APPLY_PATH = STATE_PATH.parent / "grok_bucho_mail_apply.json"


def mark_import_covered_until() -> date | None:
    """送った印は翌朝の日報メール取込で台帳に入る。取込が最後に動いた日（JST）の前日までが反映済み。読めなければ None。"""
    try:
        at = json.loads(MAIL_APPLY_PATH.read_text(encoding="utf-8")).get("last_run_at")
        return datetime.fromisoformat(str(at)).astimezone(JST).date() - timedelta(days=1)
    except Exception:  # noqa: BLE001
        return None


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
                "id": vid,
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


def is_send_day(lane: str, d: date) -> bool:
    """そのレーンで送る日か。S2 は毎日（土日も）、S9 は平日だけ。"""
    return lane in EVERY_DAY_LANES or d.weekday() < 5


def prev_send_day(lane: str, d: date) -> date:
    """前の送る日。S2 は前日（土日も飛ばさない）、S9 は前営業日。"""
    return d - timedelta(days=1) if lane in EVERY_DAY_LANES else prev_business_day(d)


def prev_day_label(lane: str) -> str:
    return "前日" if lane in EVERY_DAY_LANES else "前営業日"


# ---------------------------------------------------------------- 持ち越しの内訳・送信の書き分け・見通し（12/27 通話の要望）
LONG_STALL_DAYS = 30  # 返事から30日を超えたら「長期停滞」（だれ待ちより先に数える）
CARRY_KINDS = ("相手待ち", "AI作業待ち", "本人判断待ち", "長期停滞")
CARRY_NEXT = {
    "相手待ち": "返事を待つ。14日を超えたら催促の下書きを作る（送るのは了承の後）",
    "AI作業待ち": "受け取った返事を読んで要約し、次の返信の下書きを作る（送るのは了承の後）",
    "本人判断待ち": "松野さんが続けるか見送るかを決める（要約は日報の一覧）",
    "長期停滞": "続けるか閉じるかを一覧でまとめて決める",
}


def carry_kind(c: dict[str, Any]) -> str:
    """持ち越し1社の「次はだれの番か」。台帳のメモの書き方から決める（返事の種類の列が無いため）。

    長期停滞: 返事から30日超 ／ 本人判断待ち: 判断・回答の中身がメモにある ／
    相手待ち: こちらが最後に返した（返信送信・Web送信） ／ AI作業待ち: 受け取っただけ（返信受信）・その他
    """
    if c.get("age") is not None and c["age"] > LONG_STALL_DAYS:
        return "長期停滞"
    t = f"{c.get('kind') or ''} {c.get('note') or ''}"
    if any(k in t for k in ("判断", "回答", "返信:", "返信：")):
        return "本人判断待ち"
    if any(k in t for k in ("返信送信", "Web送信", "送付済", "催促")):
        return "相手待ち"
    return "AI作業待ち"


def carry_summary(carry: list[dict[str, Any]], prev_ids: set[str] | None, today: date) -> dict[str, Any]:
    """新規／継続／解消と、だれ待ちの内訳。前回の控え（prev_ids）が無い時は、新規＝前の送る日以降の返事・解消は数えない。

    前の送る日は S2 が前日（土日も）、S9 が前営業日。"""
    ids = {f"{c['lane']}:{c['id']}" for c in carry}
    kinds = {k: 0 for k in CARRY_KINDS}
    for c in carry:
        kinds[carry_kind(c)] += 1
    if prev_ids is None:
        new = sum(
            1 for c in carry
            if c.get("replied") and c["replied"] >= prev_send_day(str(c.get("lane") or ""), today).isoformat()
        )
        return {"total": len(carry), "new": new, "continuing": len(carry) - new, "resolved": None, "kinds": kinds, "basis": "前回の控えなし"}
    new = len(ids - prev_ids)
    return {"total": len(carry), "new": new, "continuing": len(ids & prev_ids), "resolved": len(prev_ids - ids), "kinds": kinds, "basis": "前回の控え"}


def skip_reason(note: str) -> str:
    t = note or ""
    for key, words in (
        ("ロボット確認", ("ロボット", "文字認証")),
        ("営業お断り", ("お断り", "勧誘")),
        ("フォームなし", ("フォーム未発見", "フォームなし", "サイトなし", "問合せ経路なし")),
        ("サイトの不具合", ("サイトエラー", "HTTP", "403", "500", "反応せず")),
        ("重複", ("重複",)),
        ("本人の判断で外す", ("松野判断",)),
    ):
        if any(w in t for w in words):
            return key
    return "その他"


def batch_days(state: dict[str, Any], lane: str) -> set[date]:
    """送り手へ束（候補）を渡した日。見守りの記録の offers.days と last_refill_at から。"""
    lst = ((state.get("lanes") or {}).get(lane) or {}) if isinstance(state, dict) else {}
    out: set[date] = set()
    for o in (lst.get("offers") or {}).values():
        for d in (o.get("days") or []) if isinstance(o, dict) else []:
            if _d(d):
                out.add(_d(d))
    for k in ("last_refill_at", "last_release_at"):
        if _d(lst.get(k)):
            out.add(_d(lst.get(k)))
    return out


BATCH_VALID_DAYS = 7  # S2 の束は週ごと。渡してから7日の間は「束あり」とみる
# S9 の受け渡し（送信再開・本日分）はその日の分だけ。7日ありとみると、届いていない日も「束あり」と
# 書いて送り手の「本日分が未着」と食い違った（2026-12-28・29）
LANE_BATCH_VALID_DAYS = {"s2": BATCH_VALID_DAYS, "s9": 1}


def day_breakdown(vendors: list[dict[str, Any]], marks: list[dict[str, Any]], lane: str, state: dict[str, Any],
                  start: date, end: date, covered_until: date | None = None) -> list[dict[str, Any]]:
    """日ごとの書き分け: 送信／束未着／休み（S9 の土日）／失敗（skip の理由別）／台帳未反映、と送信0の理由。

    S2 は土日も送る日なので、土日の送信0も平日と同じ理由で書く（止まりの疑いを含む。2026-12-29）。"""
    kind = LANE_KIND[lane]
    by_id = {str(v.get("id")): v for v in vendors}
    given = batch_days(state, lane)
    out = []
    d = start
    while d <= end:
        ds = d.isoformat()
        sent = sum(1 for v in vendors if _d(v.get("contacted_at")) == d)
        day_marks = [m for m in marks if m.get("list") == kind and str(m.get("marked_at") or "")[:10] == ds]
        skips: dict[str, int] = {}
        for m in day_marks:
            if str(m.get("status") or "") == "skip":
                r = skip_reason(str(m.get("note") or ""))
                skips[r] = skips.get(r, 0) + 1
        unsynced = sum(
            1 for m in day_marks
            if str(m.get("status") or "") == "contacted" and _d((by_id.get(str(m.get("vendor_id"))) or {}).get("contacted_at")) != d
        )
        valid = LANE_BATCH_VALID_DAYS.get(lane, BATCH_VALID_DAYS)
        has_batch = any(0 <= (d - g).days < valid for g in given)
        holiday = not is_send_day(lane, d)
        if sent:
            why = "送信あり"
        elif holiday:
            why = "休み（S9 は平日のみ）"
        elif not has_batch:
            why = "束未着" if lane in EVERY_DAY_LANES else "束未着（本日分の受け渡しなし）"
        elif skips and not unsynced:
            why = "送れず（失敗のみ）"
        elif unsynced:
            why = "台帳未反映"
        elif covered_until is not None and d > covered_until:
            why = "台帳未反映（印の取込待ち）"
        elif lane == "s2":
            why = "束あり・送信0（止まりの疑い）"
        else:
            why = "束あり・送信0（週の目安の内）"  # S9 は週5社ほどなので、平日の0社だけでは止まりと言わない
        out.append({"date": ds, "sent": sent, "holiday": holiday, "batch": has_batch, "skips": skips,
                    "unsynced": unsynced, "why": why})
        d += timedelta(days=1)
    return out


def business_days_after(d: date, n: int) -> date:
    """d の翌営業日から数えて n 営業日目（土日を除く。祝日は数えない）。"""
    cur, left = d, n
    while left > 0:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            left -= 1
    return cur


def outlook(open_total: int, per_day: int, today: date, *, every_day: bool = True) -> dict[str, Any]:
    """残りの見通し。S2 は土日も送るので暦日で数える（every_day=True）。"""
    days = -(-open_total // per_day) if per_day > 0 else 0
    if not days:
        finish = today
    elif every_day:
        finish = today + timedelta(days=days)
    else:
        finish = business_days_after(today, days)
    return {"open": open_total, "per_day": per_day, "business_days": days, "every_day": every_day,
            "finish": finish.isoformat()}


def build_report(today: date, *, ledgers: dict[str, list[dict[str, Any]]], marks: list[dict[str, Any]],
                 state: dict[str, Any], marks_note: str = "", prev_carry: set[str] | None = None,
                 covered_until: date | None = None) -> dict[str, Any]:
    week_start = today - timedelta(days=today.weekday())
    rep: dict[str, Any] = {"date": today.isoformat(), "yesterday": prev_send_day("s2", today).isoformat(),
                           "week_start": week_start.isoformat(), "marks_note": marks_note, "lanes": {}}
    for lane in LANES:
        yday = prev_send_day(lane, today)
        vendors = ledgers[lane]
        week = sent_rows(vendors, lane, week_start, today)
        per_day = business_days_sent(week)
        # 前日（前営業日）は今週の外のこともある（月曜の前日＝日曜）。今週の集計とは別に数える
        recent = sent_rows(vendors, lane, yday, today)
        y_n = sum(1 for r in recent if r["sent"] == yday.isoformat())
        t_n = per_day.get(today.isoformat(), 0)
        rep["lanes"][lane] = {
            "label": LANE_LABEL[lane],
            "yesterday": yday.isoformat(),
            "yesterday_label": prev_day_label(lane),
            "every_day": lane in EVERY_DAY_LANES,
            "yesterday_n": y_n,
            "today_n": t_n,
            "week_n": len(week),
            "per_day": per_day,
            "line": S2_LINE if lane == "s2" else None,
            "week_line": S9_WEEK_LINE if lane == "s9" else None,
            "sent": [r for r in recent if r["sent"] in (yday.isoformat(), today.isoformat())],
            "week_sent": week,
            "unsent": unsent_breakdown(vendors, lane, state),
            "carry": carryover(vendors, marks, lane, today),
            "total": len(vendors),
            "days": day_breakdown(vendors, marks, lane, state, today - timedelta(days=6), today, covered_until),
        }
    s2u = rep["lanes"]["s2"]["unsent"]["open_total"]
    rep["outlook"] = outlook(s2u, S2_LINE, today, every_day="s2" in EVERY_DAY_LANES)
    all_carry = [c for l in LANES for c in rep["lanes"][l]["carry"]]
    rep["carry_summary"] = carry_summary(all_carry, prev_carry, today)
    return rep


# ---------------------------------------------------------------- 表示
def line_judgement(lane_rep: dict[str, Any]) -> str:
    line = lane_rep.get("line")
    if line:
        n = max(lane_rep["yesterday_n"], lane_rep["today_n"])
        return f"{lane_rep['yesterday_n']}社 / 上限の目安{line}社" + ("（目安を超過）" if n > line else "")
    wl = lane_rep.get("week_line")
    return f"今週{lane_rep['week_n']}社 / 週{wl}社ほど"


def _zero_why(lane_rep: dict[str, Any], day: str) -> str:
    """送信0の日だけ理由を括弧で（休日・束未着・止まりの疑いなど）。"""
    for d in lane_rep.get("days") or []:
        if d["date"] == day and not d["sent"]:
            return f"（{d['why']}）"
    return ""


def carry_line(cs: dict[str, Any]) -> str:
    k = cs["kinds"]
    res = "—" if cs["resolved"] is None else str(cs["resolved"])
    return (f"新規{cs['new']}・継続{cs['continuing']}・解消{res}｜"
            f"相手待ち{k['相手待ち']}・AI作業待ち{k['AI作業待ち']}・本人判断待ち{k['本人判断待ち']}・長期停滞{k['長期停滞']}")


def outlook_unit(ol: dict[str, Any]) -> str:
    return "日" if ol.get("every_day", True) else "営業日"


def slack_text(rep: dict[str, Any]) -> str:
    """#report 本文（5行まで）。社名は入れない。"""
    s2, s9 = rep["lanes"]["s2"], rep["lanes"]["s9"]
    carry = len(s2["carry"]) + len(s9["carry"])
    held = len(s2["unsent"]["held"]) + len(s9["unsent"]["held"])
    return "\n".join(
        [
            f"[524 業者開拓 日報] {rep['date']}（詳細はPDF）",
            f"・S2 {s2['yesterday_label']} {s2['yesterday_n']}社{_zero_why(s2, s2['yesterday'])}／本日 {s2['today_n']}社（上限の目安{S2_LINE}社・土日も）・今週 {s2['week_n']}社",
            f"・S9 {s9['yesterday_label']} {s9['yesterday_n']}社{_zero_why(s9, s9['yesterday'])}／本日 {s9['today_n']}社・今週 {s9['week_n']}社（週{S9_WEEK_LINE}社ほど・平日のみ）",
            f"・未送信の残り S2 {s2['unsent']['open_total']}社（1日{S2_LINE}社で約{rep['outlook']['business_days']}{outlook_unit(rep['outlook'])}）／S9 {s9['unsent']['open_total']}社（保留 {held}社）",
            f"・持ち越し {carry}社＝{carry_line(rep['carry_summary'])}",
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
         f"<div class='sub'>前日（S2・土日も）{rep['lanes']['s2']['yesterday']}／前営業日（S9）{rep['lanes']['s9']['yesterday']}／今週 {rep['week_start']}〜。読むだけの集計（送信・台帳書換なし）。送り手は番頭さん。</div>"]
    cs, ol = rep["carry_summary"], rep["outlook"]
    p.append("<h2>0. まとめ</h2>")
    p.append(f"<div class='box'><b>持ち越し（返事あり・対応待ち）{cs['total']}社</b>：新規 {cs['new']}・継続 {cs['continuing']}・解消 "
             f"{'—（前回の控えなし）' if cs['resolved'] is None else cs['resolved']}</div>")
    p.append(_t([[k, cs["kinds"][k], CARRY_NEXT[k]] for k in CARRY_KINDS], ["だれ待ち", "社数", "次の一手"]))
    p.append(f"<div class='sub'>だれ待ちの決め方: 返事から{LONG_STALL_DAYS}日超＝長期停滞／メモに判断・回答の中身＝本人判断待ち／"
             "こちらが最後に返した＝相手待ち／受け取っただけ＝AI作業待ち（台帳に返事の種類の列が無いため、メモの書き方で分けています）</div>")
    if ol.get("every_day", True):
        how = f"（土日も送る前提・祝日も数える。毎日{ol['per_day']}社送れた場合 {ol['finish']} ごろ）"
    else:
        how = f"（土日を除く・祝日は数えない。毎営業日{ol['per_day']}社送れた場合 {ol['finish']} ごろ）"
    p.append(f"<div class='box'><b>残りの見通し</b>：S2 未送信 {ol['open']}社 ÷ 1日{ol['per_day']}社 ＝ 約{ol['business_days']}{outlook_unit(ol)}"
             + how + "</div>")
    summ = [[LANE_LABEL[l], rep["lanes"][l]["yesterday_n"], rep["lanes"][l]["today_n"], rep["lanes"][l]["week_n"],
             line_judgement(rep["lanes"][l]), rep["lanes"][l]["unsent"]["open_total"], len(rep["lanes"][l]["carry"])]
            for l in LANES]
    p.append("<h2>1. 実送信（6社の線との比べ）</h2>")
    p.append(_t(summ, ["レーン", "前日（S2）／前営業日（S9）", "本日", "今週", "線との比べ", "未送信の残り", "持ち越し"]))
    p.append("<div class='sub'>S2 の6社は「全担当合計で1日の最大」でノルマではない（12/16〜）。S2 は土日も送る（12/29〜）。S9 は平日だけ・週5社ほどのまま。</div>")
    p.append("<h3>日ごとの書き分け（直近7日）</h3>")
    drows = []
    for l in LANES:
        for d in rep["lanes"][l]["days"]:
            sk = "・".join(f"{k}{n}" for k, n in sorted(d["skips"].items())) or "0"
            dd = _d(d["date"])
            kind_day = "休み（平日のみ）" if d["holiday"] else ("送る日（土日）" if dd and dd.weekday() >= 5 else "送る日")
            drows.append([d["date"], LANE_LABEL[l], d["sent"], "あり" if d["batch"] else "未着", kind_day,
                          sk, d["unsynced"], d["why"]])
    p.append(_t(drows, ["日", "レーン", "送信", "束", "送る日か", "失敗（skip の理由別）", "台帳未反映", "送信0の理由"]))
    p.append(f"<div class='sub'>束＝送り手へ候補を渡した記録（S2 は渡してから{BATCH_VALID_DAYS}日、S9 は渡した日だけありとみる）。台帳未反映＝送った印はあるが台帳の送信日がその日でない社。</div>")
    rows = [[r["sent"], LANE_LABEL[r["lane"]], r["name"], r["channel"], r["source"] or "-"]
            for l in LANES for r in rep["lanes"][l]["sent"]]
    p.append("<h3>送った先（S2 は前日・S9 は前営業日、と本日）</h3>")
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


def load_prev_carry(out_dir: Path, today: date) -> set[str] | None:
    """前回（今日より前でいちばん新しい日）の持ち越しの控え。無ければ None。"""
    prev = sorted(p for p in out_dir.glob("carry_*.json") if p.stem[6:] < today.isoformat())
    if not prev:
        return None
    try:
        return set(json.loads(prev[-1].read_text(encoding="utf-8")).get("ids") or [])
    except Exception:  # noqa: BLE001
        return None


def save_carry(out_dir: Path, today: date, rep: dict[str, Any]) -> None:
    ids = sorted(f"{c['lane']}:{c['id']}" for l in LANES for c in rep["lanes"][l]["carry"])
    (out_dir / f"carry_{today.isoformat()}.json").write_text(json.dumps({"date": today.isoformat(), "ids": ids}), encoding="utf-8")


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
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rep = build_report(today, ledgers=ledgers, marks=marks, state=load_stall_state(), marks_note=marks_note,
                       prev_carry=load_prev_carry(OUT_DIR, today), covered_until=mark_import_covered_until())
    save_carry(OUT_DIR, today, rep)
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

"""アイテム500 空室の見直しの知らせ（vacancy_rent_watch.py から呼ぶ）。

目安（2026-12-19 松野さん）: 空室が設定の日数以上で、業者からの反響が設定の件数以下なら #ai-hub に1行。
目安の数字・物件名・金額・Gmail の検索条件はコードに書かない。すべて OneDrive の config.json:

  "alert": {"vacancy_days": <日数>, "max_inquiries": <件数>},
  "inquiry_gmail": {"query": "<Gmail 検索（宛先など）>", "exclude_from": ["<数えない送り主の一部>"],
                    "keywords": ["内見", "申込", ...], "exclude_subject": ["自動返信", ...]},
  "units": [{..., "inquiry": {"match_terms": ["<件名・本文に出る物件の呼び名>"],
                              "since": "YYYY-MM-DD", "manual_count": null, "manual_note": ""}}]

反響の数え方: 宛先の受信のうち、送り主が exclude_from に、件名が exclude_subject に当たらず、件名か本文（引用より前）に
match_terms のどれかがあり、かつ keywords のどれかがあるもの。Gmail は読むだけ（515 と同じ token）。
読めない時は「不明」。0件として扱わない。manual_count は手で足す件数（Gmail の件数に足す）。
同じ空室（部屋名＋退去日）で知らせるのは1回だけ。状態は ~/.jarvis_state/vacancy_rent_watch/alerts.json。
"""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

QUOTE_MARKERS = ("-----Original Message-----", "---------- Forwarded message", "\n>", "\n＞", "From: ", "差出人:", "送信元:")


def state_path() -> Path:
    d = Path(os.environ.get("VACANCY_RENT_WATCH_STATE_DIR") or "~/.jarvis_state/vacancy_rent_watch").expanduser()
    return d / "alerts.json"


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


def _before_quote(body: str) -> str:
    """返信の引用より前だけ（こちらの募集メールの引用で数えないため）。"""
    b = body or ""
    cut = [i for i in (b.find(m) for m in QUOTE_MARKERS) if i > 0]
    # 本文は空白が詰められて1行になっていることがある（515 の読み方）。「 >」以降は引用とみなす
    for pat in (r"(^|\s)[>＞]", r"20\d\d[年/][^>]{0,60}(wrote:|書きました)"):
        m = re.search(pat, b)
        if m and m.start() > 0:
            cut.append(m.start())
    return b[: min(cut)] if cut else b


def is_inquiry(msg: dict, unit_inq: dict, gcfg: dict) -> bool:
    frm = _norm(msg.get("from", "")).lower()
    if any(x.lower() in frm for x in gcfg.get("exclude_from") or [] if x):
        return False
    subj = _norm(msg.get("subject", ""))
    if any(_norm(x) in subj for x in gcfg.get("exclude_subject") or [] if x):
        return False
    body = _norm(_before_quote(msg.get("body", "")))
    text = subj + "\n" + body
    terms = [_norm(t) for t in unit_inq.get("match_terms") or [] if t]
    if terms and not any(t in text for t in terms):
        return False
    return any(_norm(k) in text for k in gcfg.get("keywords") or [] if k)


def gmail_fetch(query: str) -> list[dict]:
    """515 の空室検知と同じ読み方（admin の token・gmail.readonly）。失敗は例外のまま上へ。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import vacancy_notice_detect as vnd  # noqa: E402

    msgs = vnd.gmail_search(query)
    if len(msgs) >= vnd.MAX_MESSAGES:  # 上限で切れた＝数え切れていない。0件や少ない件数にしない
        raise RuntimeError(f"検索が {vnd.MAX_MESSAGES} 件の上限に当たった（query を絞る）")
    return msgs


def count_inquiries(unit: dict, gcfg: dict, today: date,
                    fetch: Optional[Callable[[str], list[dict]]] = None) -> dict:
    """{"gmail": int|None, "manual": int|None, "total": int|None, "error": str, "hits": [...]}"""
    inq = unit.get("inquiry") or {}
    manual = inq.get("manual_count")
    manual = int(manual) if isinstance(manual, (int, float)) or (isinstance(manual, str) and manual.isdigit()) else None
    out: dict[str, Any] = {"gmail": None, "manual": manual, "total": None, "error": "", "hits": []}
    if not gcfg.get("query") or not gcfg.get("keywords"):
        out["error"] = "config に inquiry_gmail（query・keywords）が無い"
    else:
        since = date.fromisoformat(inq.get("since") or unit["move_out"])
        q = f"{gcfg['query']} after:{(since - timedelta(days=1)):%Y/%m/%d} before:{(today + timedelta(days=1)):%Y/%m/%d}"
        try:
            msgs = (fetch or gmail_fetch)(q)
            hits = [m for m in msgs if is_inquiry(m, inq, gcfg)]
            out["gmail"] = len(hits)
            out["hits"] = [{"received_at": m.get("received_at", ""), "from": m.get("from", "")} for m in hits]
        except Exception as e:  # noqa: BLE001 — 読めない時は不明にする
            out["error"] = f"Gmail が読めない: {type(e).__name__}: {e}"[:200]
    if out["gmail"] is not None:
        out["total"] = out["gmail"] + (manual or 0)
    elif manual:  # Gmail は不明でも、手で足した件数があれば「少なくともその件数」
        out["total"] = manual
        out["at_least"] = True
    return out


def median_gaps(unit: dict, totals: list[int]) -> dict[str, int]:
    """家賃＋共益費と、近所の家賃＋管理費の中央値との差（ラベルごと）。"""
    if not totals:
        return {}
    med = int(statistics.median(totals))
    fee = int(unit.get("common_fee") or 0)
    return {label: int(rent) + fee - med for label, rent in (unit.get("rents") or {}).items()}


def judge(unit: dict, cfg: dict, days: int, inq: dict) -> dict:
    """結果: hit（知らせる）／miss（当たらない）／unknown（反響が読めない）／no_rule（目安が無い）。"""
    al = cfg.get("alert") or {}
    if "vacancy_days" not in al or "max_inquiries" not in al:
        return {"result": "no_rule", "why": "config に alert（vacancy_days・max_inquiries）が無い"}
    need_days, max_inq = int(al["vacancy_days"]), int(al["max_inquiries"])
    if days < need_days:
        return {"result": "miss", "why": f"空室{days}日（目安{need_days}日に届かない）"}
    if inq.get("total") is None:
        return {"result": "unknown", "why": f"空室{days}日・反響は不明（{inq.get('error') or '読めない'}）"}
    if inq["total"] > max_inq:
        return {"result": "miss", "why": f"空室{days}日・反響{inq['total']}件（目安{max_inq}件を超える）"}
    return {"result": "hit", "why": f"空室{days}日・反響{inq['total']}件（目安 {need_days}日以上・{max_inq}件以下）"}


def alert_key(unit: dict) -> str:
    return f"{unit['name']}|{unit['move_out']}"


def slack_line(unit: dict, days: int, gaps: dict[str, int], inq_total: int) -> str:
    """#ai-hub に1行。物件名・号室・空室日数・中央値との差だけ（入居者情報・件名・本文は入れない）。"""
    g = "／".join(f"{k}{'+' if v > 0 else '±' if v == 0 else ''}{v:,}円" for k, v in gaps.items()) or "差は未計算"
    return f"【500 空室見張り】{unit['name']}・空室{days}日・反響{inq_total}件→条件見直しの目安（近所中央値との差 {g}）"


def post_hub(text: str, dry_run: bool) -> bool:
    if os.environ.get("VACANCY_RENT_WATCH_SLACK_DISABLE") == "1":
        print(f"# slack disabled: #ai-hub {text}", file=sys.stderr)
        return False
    cmd = [sys.executable, str(Path(__file__).resolve().parent / "jarvis_slack_webhook_post.py"),
           "--channel", "hub", "--agent", "000", "--signal", "off", "--no-fb-footer", "--text", text]
    if dry_run:
        cmd.append("--dry-run")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if dry_run:
        print(r.stdout.strip(), file=sys.stderr)
        return False
    ok = r.returncode == 0 and "Webhook 未設定" not in (r.stdout or "")
    print(f"# slack #ai-hub rc={r.returncode} {'ok' if ok else 'ng'}", file=sys.stderr)
    return ok


def _read_state(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def evaluate(cfg: dict, today: date, totals: list[int], *, notify: bool, dry_run: bool,
             fetch: Optional[Callable[[str], list[dict]]] = None,
             post: Callable[[str, bool], bool] = post_hub) -> list[dict]:
    """部屋ごとに判定し、当たりで未通知なら知らせる。dry_run は状態を書かず、本物の #ai-hub に出さない。"""
    sp = state_path()
    state = _read_state(sp)
    out = []
    for u in cfg.get("units") or []:
        days = (today - date.fromisoformat(u["move_out"])).days
        inq = count_inquiries(u, cfg.get("inquiry_gmail") or {}, today, fetch)
        j = judge(u, cfg, days, inq)
        gaps = median_gaps(u, totals)
        rec = {"unit": u["name"], "days": days, "inquiries": inq, "gaps": gaps, **j, "notified": ""}
        key = alert_key(u)
        if j["result"] == "hit":
            line = slack_line(u, days, gaps, inq["total"])
            rec["line"] = line
            if key in state:
                rec["notified"] = f"通知済み（{state[key].get('at', '')}）"
            elif notify:
                if post(line, dry_run):
                    state[key] = {"at": datetime.now().isoformat(timespec="seconds"), "days": days}
                    rec["notified"] = "#ai-hub に出した"
                else:
                    rec["notified"] = "試し（出していない）" if dry_run else "出せなかった（次回また試す）"
        out.append(rec)
    if notify and not dry_run:
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


LABEL = {"hit": "当たり（知らせる）", "miss": "外れ", "unknown": "不明（反響が読めない）", "no_rule": "目安なし"}


def report_lines(cfg: dict, recs: list[dict]) -> list[str]:
    al = cfg.get("alert") or {}
    lines = ["## 0. 見直しの目安の判定", "",
             f"目安: 空室{al.get('vacancy_days', '未設定')}日以上で、業者からの反響が{al.get('max_inquiries', '未設定')}件以下なら #ai-hub に1行（同じ空室で1回だけ）。", "",
             "| 部屋 | 空室日数 | 反響（Gmail＋手入力） | 判定 | 理由 | 知らせ |", "|---|---|---|---|---|---|"]
    for r in recs:
        i = r["inquiries"]
        g = "不明" if i["gmail"] is None else f"{i['gmail']}件"
        m = "" if i.get("manual") is None else f"＋手{i['manual']}件"
        lines.append(f"| {r['unit']} | {r['days']}日 | {g}{m} | {LABEL.get(r['result'], r['result'])} | {r['why']} | {r['notified'] or '—'} |")
    lines.append("")
    return lines

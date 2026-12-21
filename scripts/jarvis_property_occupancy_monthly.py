#!/usr/bin/env python3
"""118 号室入居台帳: 毎月の送金明細で号室の入居・空室を確定する。

流れ（docs/AIエージェントチーム/100_連絡・物件動向把握室/118_号室入居台帳/flow.md と同じ番号）:
  3 新しい送金明細を読む（OneDrive の PDF は cp してから読む＝Errno 11 回避）
    紙明細の写真は .jarvis_state/hp_remittance_*.json（写真の読み取り結果）を読む
  4 部屋行を「入金／退去日つき／空欄／空室表記」に分け、号室×月の状態を出す
  5 やり取りの予兆（sync_meta.occupancy_mail_signals）を読む（status は変えない）
  6 今の property_units と照合
  7 食い違いだけ sync_meta.occupancy_confirm_pending へ（Jarvis /properties の確認ボタン）
  8 確定分を保存（status・memo_log・events は部屋×月で1件）
  9 保存後に status=occupied の戸数を読み直して反映確認（MQ の Q が読む値）
 10 変化・新しい確認待ち・読めない明細があった時だけ Slack #report

ルール（2026-12-06 松野さん）:
  - 月の正は送金明細。退去月は入居扱い、翌月から空室（退去日を過ぎたら空室）
  - 明細で空欄だけ（退去の記載・予兆なし）は自動で空室にせず確認ボタンへ
  - 明細が2か月より古い号室は変えない（明細が届いていない＝基準なしとは扱わない）

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python scripts/jarvis_property_occupancy_monthly.py            # 判定だけ（保存しない）
  python scripts/jarvis_property_occupancy_monthly.py --push     # 保存＋変化時だけ #report
  python scripts/jarvis_property_occupancy_monthly.py --push --no-slack
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state"
OUT_PATH = STATE_DIR / "occupancy_monthly.json"
NOTIFIED_PATH = STATE_DIR / "occupancy_monthly_notified.json"

sys.path.insert(0, str(REPO / "scripts"))

PENDING_KEY = "occupancy_confirm_pending"
DECISIONS_KEY = "occupancy_decisions"
SIGNALS_KEY = "occupancy_mail_signals"
ZEN = str.maketrans("０１２３４５６７８９．", "0123456789.")
STALE_MONTHS = 2

# 状態の強さ（同じ月に複数の明細がある時）
STATE_PRIORITY = {"moveout": 5, "vacant_marked": 4, "paid": 3, "tenant_no_payment": 2, "blank": 1}


# ---------- 月の計算 ----------

def ym_of(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def ym_add(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    k = y * 12 + (m - 1) + n
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def ym_diff(a: str, b: str) -> int:
    """a - b（月数）"""
    return (int(a[:4]) * 12 + int(a[5:7])) - (int(b[:4]) * 12 + int(b[5:7]))


# ---------- 4 明細の部屋行 → 状態 ----------

def _row(source: str, ym: str | None, pid: str | None, room: str, state: str, file: str, **kw: Any) -> dict[str, Any]:
    return {"source": source, "ym": ym, "property_id": pid, "room": room, "state": state, "file": file, **kw}


def parse_tcell_status(text: str, file_name: str, folder_date: str | None, pid: str | None) -> list[dict[str, Any]]:
    """管理会社の精算振込明細（部屋 入金日 入金額 該当年月 …）。

    行に金額 → paid／金額のあとに「M月D日 退去」→ moveout／部屋番号だけの行 → blank。
    """
    row_yms = [f"{int(y):04d}-{int(m):02d}" for y, m in re.findall(r"(\d{4})年(\d{1,2})月(?!\d{1,2}日)", text)]
    ym: str | None = None
    # 見出しの「(YYYY年M月分)」は全角・半角の括弧が混ざって出ることがある（実物で確認・2026-12-21）
    hm = re.search(r"[(（](\d{4})年(\d{1,2})月分[)）]", text)
    if hm:
        ym = f"{int(hm.group(1)):04d}-{int(hm.group(2)):02d}"
    elif row_yms:
        # 同数の時は新しい月。set の順は起動ごとに変わるので、件数だけで max を取ると月が揺れる
        ym = max(set(row_yms), key=lambda v: (row_yms.count(v), v))
    else:
        fm = re.search(r"(\d{1,2})月分", file_name)
        if fm and folder_date:
            y = int(folder_date[:4])
            mon = int(fm.group(1))
            if mon == 12 and folder_date[5:7] == "01":
                y -= 1
            ym = f"{y:04d}-{mon:02d}"
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^(\d{3})(?:\s+(.*))?$", line)
        if not m:
            continue
        room, rest = m.group(1), (m.group(2) or "").strip()
        if room in seen:
            continue
        if not rest:
            seen.add(room)
            out.append(_row("tcell_pdf", ym, pid, room, "blank", file_name))
            continue
        if "¥" not in rest and not re.search(r"[\d,]{4,}", rest):
            continue
        seen.add(room)
        mo = re.search(r"(\d{1,2})月\s*(\d{1,2})日\s*退去", rest)
        if mo and ym:
            mon, day = int(mo.group(1)), int(mo.group(2))
            y = int(ym[:4]) + (1 if mon < int(ym[5:7]) - 6 else 0)
            out.append(_row("tcell_pdf", ym, pid, room, "moveout", file_name, moveout_on=f"{y:04d}-{mon:02d}-{day:02d}"))
        else:
            out.append(_row("tcell_pdf", ym, pid, room, "paid", file_name))
    return out


def parse_leaf_status(text: str, file_name: str, ym: str | None, pid: str | None) -> list[dict[str, Any]]:
    """物件別送金明細書《明細》の行 `YYYY/MM` + 部屋番号 → paid（空 → vacant_marked）。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r"(\d{4})/(\d{2})(\d{3})([^\n]*)", text):
        room = m.group(3)
        if room in seen:
            continue
        seen.add(room)
        row_ym = f"{m.group(1)}-{m.group(2)}"
        state = "vacant_marked" if "空" in m.group(4) else "paid"
        out.append(_row("leaf_pdf", ym or row_ym, pid, room, state, file_name))
    return out


def parse_minitech_status(text: str, file_name: str, ym: str | None, pid: str | None) -> list[dict[str, Any]]:
    """送金のご案内の部屋ブロック。空 → vacant_marked／家主様管理・（ ）だけ → 対象外／
    当月の家賃行あり → paid／契約者名だけ → tenant_no_payment（滞納の可能性）。"""
    hm = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*[　 ]*◇◇\s*送金", text)
    if hm:
        ym = f"{int(hm.group(1)):04d}-{int(hm.group(2)):02d}"
    body = text.split("《　未納内訳　》")[0]
    blocks: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    current: str | None = None
    for raw in body.splitlines():
        line = raw.strip()
        rm = re.match(r"^(\d{3})\s+(.*)$", line)
        if rm and not re.match(r"^\d{3}\s*-", line):
            room, rest = rm.group(1), rm.group(2)
            if room in blocks:
                current = None
                continue
            if "家主様管理" in rest or rest.lstrip().startswith(("（", "(")):
                current = None
                continue
            blocks[room] = {"vacant": "空" in rest.split("家賃")[0], "paid": False}
            order.append(room)
            current = room
            line = rest
        if current is None:
            continue
        n = line.translate(ZEN)
        mm = re.search(r"(\d{2})\.(\d{2})\s*家賃", n)
        if mm and ym and f"20{mm.group(1)}-{mm.group(2)}" == ym:
            blocks[current]["paid"] = True
    out: list[dict[str, Any]] = []
    for room in order:
        b = blocks[room]
        state = "vacant_marked" if b["vacant"] else ("paid" if b["paid"] else "tenant_no_payment")
        out.append(_row("minitech_pdf", ym, pid, room, state, file_name))
    return out


def photo_status(data: dict[str, Any], file_name: str) -> list[dict[str, Any]]:
    """紙明細の写真の読み取り結果（hp_remittance_*.json）。rent_yen あり → paid、空室の注記 → vacant_marked。"""
    if data.get("source") != "homeplanner_photo":
        return []
    ym = data.get("ym")
    pid = data.get("property_id")
    out: list[dict[str, Any]] = []
    for r in data.get("rooms") or []:
        room = str(r.get("room") or "").strip()
        if not room:
            continue
        remark = str(r.get("remark") or "")
        if "空室" in remark or r.get("vacant"):
            state = "vacant_marked"
        elif r.get("rent_yen") is not None:
            state = "paid"
        else:
            state = "blank"
        out.append(_row("photo", ym, pid, room, state, file_name))
    return out


def collect_statement_rows() -> tuple[list[dict[str, Any]], list[str]]:
    import jarvis_rent_deposit_ingest as ing

    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for path in ing.iter_tcell_pdfs():
        try:
            text = ing.pdf_text(path)
            pid = ing.match_property(text) or ing.match_property(path.name)
            folder = path.parent.name if re.match(r"\d{4}-\d{2}-\d{2}$", path.parent.name) else None
            rows.extend(parse_tcell_status(text, path.name, folder, pid))
        except Exception as e:
            errors.append(f"tcell {path.name}: {e}")
    for path in ing.iter_leaf_pdfs():
        try:
            text = ing.pdf_text(path)
            m = ing.LEAF_NAME_RE.search(path.name)
            ym = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}" if m else None
            rows.extend(parse_leaf_status(text, path.name, ym, ing.match_property(text) or "grandole-i"))
        except Exception as e:
            errors.append(f"leaf {path.name}: {e}")
    for path in ing.iter_minitech_pdfs():
        try:
            text = ing.pdf_text(path)
            m = ing.MINI_NAME_RE.search(path.name)
            ym = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}" if m else None
            rows.extend(parse_minitech_status(text, path.name, ym, ing.match_property(text) or "grandole-i"))
        except Exception as e:
            errors.append(f"minitech {path.name}: {e}")
    for path in sorted(STATE_DIR.glob("hp_remittance_*.json")):
        try:
            rows.extend(photo_status(json.loads(path.read_text(encoding="utf-8")), path.name))
        except Exception as e:
            errors.append(f"photo {path.name}: {e}")
    return [r for r in rows if r.get("ym") and r.get("property_id")], errors


# ---------- 6 照合 ----------

def decide_unit(
    unit_id: str,
    rows: list[dict[str, Any]],
    db_status: str,
    vacant_signals: list[str],
    today: date,
) -> dict[str, Any] | None:
    """号室1つの判定。戻り値 None＝明細なし。

    action: none（一致）／apply（明細で確定・自動）／confirm（確認ボタン）／stale（明細が古い）
    """
    if not rows:
        return None
    by_ym: dict[str, dict[str, Any]] = {}
    for r in rows:
        cur = by_ym.get(r["ym"])
        if cur is None or STATE_PRIORITY[r["state"]] > STATE_PRIORITY[cur["state"]]:
            by_ym[r["ym"]] = r
    latest_ym = max(by_ym)
    row = by_ym[latest_ym]
    base = {"unit_id": unit_id, "ym": latest_ym, "state": row["state"], "current_status": db_status,
            "evidence": [f"{row['source']} {latest_ym} {row['state']}"]}
    if ym_diff(ym_of(today), latest_ym) > STALE_MONTHS:
        return {**base, "action": "stale", "target": db_status, "reason": "明細が2か月より古い"}

    state = row["state"]
    target, auto, reason, event_on = "occupied", True, "当月の入金あり", f"{latest_ym}-01"
    if state == "moveout":
        mo = row.get("moveout_on") or f"{latest_ym}-28"
        if today.isoformat() > mo:
            target, reason, event_on = "vacant", f"{mo[5:7]}/{mo[8:10]} 退去（翌月から空室）", mo
        else:
            reason = f"{mo[5:7]}/{mo[8:10]} 退去予定（退去月は入居）"
        base["moveout_on"] = mo
    elif state == "vacant_marked":
        target, reason = "vacant", "明細に空室の記載"
    elif state == "tenant_no_payment":
        reason = "契約者の記載あり・当月の入金なし（滞納の可能性）"
        auto = db_status == "occupied"
    elif state == "blank":
        prev = by_ym.get(ym_add(latest_ym, -1))
        target = "vacant"
        if prev and prev["state"] == "moveout":
            reason = f"前月に退去の記載・{latest_ym} は空欄"
            event_on = prev.get("moveout_on") or event_on
            base["evidence"].append(f"{prev['source']} {prev['ym']} moveout {prev.get('moveout_on')}")
        elif vacant_signals:
            reason = "明細が空欄・やり取りに退去／募集の予兆"
            base["evidence"].append("予兆 " + ", ".join(vacant_signals[-2:]))
        else:
            reason = "明細が空欄（退去の記載・予兆なし）"
            auto = False
    base.update({"target": target, "reason": reason, "event_on": event_on})
    if target == db_status:
        return {**base, "action": "none"}
    return {**base, "action": "apply" if auto else "confirm"}


def build_plan(
    units: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    signals: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    today: date,
) -> list[dict[str, Any]]:
    by_unit: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_unit.setdefault(f"{r['property_id']}-{r['room']}", []).append(r)
    decided = {str(d.get("key")): d for d in decisions}
    plan: list[dict[str, Any]] = []
    for u in units:
        uid = u["id"]
        sig = [
            str(s.get("occurred_on"))
            for s in signals
            if f"{s.get('property_id')}-{s.get('room')}" == uid and s.get("event_type") == "vacant"
            and str(s.get("occurred_on") or "") >= ym_add(ym_of(today), -4)
        ]
        d = decide_unit(uid, by_unit.get(uid, []), u.get("status") or "occupied", sig, today)
        if d is None:
            continue
        d["key"] = f"{uid}|{d['ym']}"
        if d["action"] == "confirm" and d["key"] in decided:
            d["action"] = "decided"
            d["decision_id"] = decided[d["key"]].get("decision_id")
        plan.append(d)
    return plan


# ---------- 8〜10 保存・反映確認・報告 ----------

def sb_client():
    from supabase import create_client

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    return create_client(url, key)


def _meta_list(sb: Any, key: str) -> list[dict[str, Any]]:
    r = sb.table("sync_meta").select("value").eq("key", key).limit(1).execute()
    if not r.data:
        return []
    v = json.loads(r.data[0].get("value") or "[]")
    return v if isinstance(v, list) else []


def apply_plan(sb: Any, plan: list[dict[str, Any]], units: dict[str, dict[str, Any]], run_id: str) -> dict[str, Any]:
    now = datetime.now(JST).isoformat(timespec="seconds")
    applied: list[dict[str, Any]] = []
    for d in plan:
        if d["action"] != "apply":
            continue
        row = units[d["unit_id"]]
        payload = dict(row.get("payload") or {})
        log = list(payload.get("memo_log") or [])
        label = "空室" if d["target"] == "vacant" else "入居"
        log.append({"at": now, "text": f"118 送金明細 {d['ym']}: {label}（{d['reason']}）", "source": "remittance"})
        payload["memo_log"] = log[-80:]
        payload["occupancy_run_id"] = run_id
        sb.table("property_units").update(
            {"status": d["target"], "payload": payload, "updated_at": now}
        ).eq("id", d["unit_id"]).execute()
        dedupe = f"{d['unit_id']}|{d['ym']}|{d['target']}"
        dup = (
            sb.table("property_occupancy_events").select("id")
            .eq("property_id", row["property_id"]).eq("room", row["room"])
            .eq("event_type", d["target"]).gte("occurred_on", f"{ym_add(d['ym'], -1)}-01")
            .execute().data
        )
        if not dup:
            sb.table("property_occupancy_events").insert({
                "occurred_on": d["event_on"],
                "event_type": d["target"],
                "property_id": row["property_id"],
                "property_name": row.get("property_name"),
                "room": row["room"],
                "source": "remittance",
                "ref": f"118 送金明細 {d['ym']}",
                "note": d["reason"],
                "payload": {"dedupe_key": dedupe, "run_id": run_id, "evidence": d["evidence"]},
            }).execute()
        applied.append(d)

    confirm = [
        {
            "key": d["key"], "unit_id": d["unit_id"], "ym": d["ym"], "reason": d["reason"],
            "current_status": d["current_status"], "suggested": d["target"],
            "evidence": d["evidence"], "run_id": run_id,
        }
        for d in plan if d["action"] == "confirm"
    ]
    sb.table("sync_meta").upsert({"key": PENDING_KEY, "value": json.dumps(confirm, ensure_ascii=False), "updated_at": now}).execute()

    from jarvis_property_occupancy_from_mail import write_occupancy_summary

    summary = write_occupancy_summary(sb, now)
    # 9 反映確認: MQ の Q は property_units の status=occupied を数える
    expected = sum(
        1 for uid, u in units.items()
        if (next((d["target"] for d in applied if d["unit_id"] == uid), u.get("status"))) == "occupied"
    )
    actual = len(sb.table("property_units").select("id").eq("status", "occupied").execute().data or [])
    return {"applied": applied, "confirm": confirm, "summary": summary,
            "occupied_expected": expected, "occupied_actual": actual, "reflected": expected == actual}


def _load_notified() -> dict[str, Any]:
    try:
        return json.loads(NOTIFIED_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def report(result: dict[str, Any], errors: list[str], run_id: str, *, slack: bool) -> str | None:
    notified = _load_notified()
    prev_confirm = set(notified.get("confirm") or [])
    prev_errors = set(notified.get("errors") or [])
    new_confirm = [c for c in result["confirm"] if c["key"] not in prev_confirm]
    new_errors = [e.split(":")[0] for e in errors if e.split(":")[0] not in prev_errors]
    lines: list[str] = []
    for d in result["applied"]:
        lines.append(f"・{d['unit_id']} → {'空室' if d['target'] == 'vacant' else '入居'}（{d['reason']}）")
    if new_confirm:
        lines.append(f"・確認待ち {len(new_confirm)} 件（Jarvis 所有物件の画面で入居／空室を押す）")
    if new_errors:
        lines.append(f"・読めなかった明細 {len(new_errors)} 件")
    if not result["reflected"]:
        lines.append(f"・反映ずれ: 入居 期待 {result['occupied_expected']} / 実際 {result['occupied_actual']}")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    NOTIFIED_PATH.write_text(json.dumps({
        "confirm": [c["key"] for c in result["confirm"]],
        "errors": sorted(prev_errors | {e.split(":")[0] for e in errors}),
        "updated": run_id,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not lines:
        return None
    s = result["summary"]
    text = "\n".join([
        "【報告】118 号室入居台帳",
        f"入居 {s.get('occupied')} / {s.get('total')} 戸（反映{'確認済' if result['reflected'] else 'ずれあり'}）",
        *lines,
        f"run: {run_id}",
    ])
    if slack:
        subprocess.run(
            [sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
             "--channel", "report", "--agent", "118", "--text", text],
            cwd=str(REPO), check=False, timeout=60,
        )
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="保存する（無ければ判定だけ）")
    ap.add_argument("--no-slack", action="store_true")
    ap.add_argument("--today", help="判定日 YYYY-MM-DD（検証用）")
    args = ap.parse_args(argv)
    today = date.fromisoformat(args.today) if args.today else datetime.now(JST).date()
    run_id = datetime.now(JST).strftime("occ118-%Y%m%d-%H%M%S")

    rows, errors = collect_statement_rows()
    sb = sb_client()
    units_list = sb.table("property_units").select("*").execute().data or []
    units = {u["id"]: u for u in units_list}
    try:
        signals = _meta_list(sb, SIGNALS_KEY)
        decisions = _meta_list(sb, DECISIONS_KEY)
    except Exception as e:  # 読取失敗を「基準なし」と扱わない: 止める
        print(f"# sync_meta 読取失敗のため中止: {e}", file=sys.stderr)
        return 1
    plan = build_plan(units_list, rows, signals, decisions, today)

    out: dict[str, Any] = {"run_id": run_id, "today": today.isoformat(), "rows": len(rows),
                           "errors": errors, "plan": plan}
    if args.push:
        result = apply_plan(sb, plan, units, run_id)
        out.update({k: v for k, v in result.items() if k != "summary"})
        out["report"] = report(result, errors, run_id, slack=not args.no_slack)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    counts: dict[str, int] = {}
    for d in plan:
        counts[d["action"]] = counts.get(d["action"], 0) + 1
    print(f"# {run_id} rows={len(rows)} errors={len(errors)} plan={counts} → {OUT_PATH}")
    for d in plan:
        if d["action"] != "none":
            print(f"  - {d['unit_id']} {d['ym']} {d['state']} {d['current_status']}→{d['target']} [{d['action']}] {d['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

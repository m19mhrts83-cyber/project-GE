#!/usr/bin/env python3
"""
Jarvis: 状況ウォッチ集約（Phase 0）

既存 .jarvis_state / watch status を読み、判定カードを JSON に書き出す。
新規ログインは行わない。

  python scripts/jarvis_situation_watch.py
  python scripts/jarvis_situation_watch.py --json   # stdout のみ
  python scripts/jarvis_situation_watch.py --write  # 既定で書き出しもする
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE = REPO / ".jarvis_state"
YAML_PATH = REPO / "config" / "situation_watch.yaml"
OUT_PATH = STATE / "situation_watch.json"
ARCHIVE_PATH = STATE / "situation_watch_archive.json"
WATCH_STATUS = (
    REPO / "line_unofficial_poc" / ".line_auth" / ".chrline_open_chat_watch_status.json"
)
# P815 正本・旧815 互換（実行時に存在側を選ぶ）
_OPENCHAT_CANDS = [
    Path.home()
    / "Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
    / "C2_ルーティン作業/26_パートナー社への相談/P815_神大家オプチャ",
    Path.home()
    / "Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
    / "C2_ルーティン作業/26_パートナー社への相談/815_神大家オプチャ",
]
OPENCHAT_MD_GLOB = next((p for p in _OPENCHAT_CANDS if p.is_dir()), _OPENCHAT_CANDS[0])


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def today() -> date:
    return datetime.now(JST).date()


def load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _yaml_safe_loader() -> type:
    """libyaml 入りの PyYAML なら C 版の SafeLoader（同じ結果で約10倍速い）、無ければ純 Python 版。

    2026-12-21 アイテム570（PyYAML 6.0.3→6.0.5 の還元）で試しに1本だけ寄せた。
    結果が同じことは scripts/tests/test_pyyaml_loader_compat.py で確かめる。
    """
    return getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def load_registry() -> dict[str, Any]:
    if not YAML_PATH.is_file():
        return {"version": 1, "popup_levels": ["attention", "warn"], "items": []}
    text = YAML_PATH.read_text(encoding="utf-8")
    return yaml.load(text, Loader=_yaml_safe_loader()) or {}


def load_archive() -> dict[str, Any]:
    data = load_json(ARCHIVE_PATH)
    if not data:
        return {"archived": {}}
    if "archived" not in data:
        data["archived"] = {}
    return data


def save_archive(data: dict[str, Any]) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = now_iso()
    ARCHIVE_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    t = str(s).strip()
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%Y-%m",
    ):
        try:
            if fmt == "%Y-%m":
                return datetime.strptime(t[:7], fmt).replace(tzinfo=JST)
            if fmt == "%Y-%m-%d":
                return datetime.strptime(t[:10], fmt).replace(tzinfo=JST)
            if "%z" in fmt and (t.endswith("Z") or "+" not in t[-6:] and t.count("-") >= 2):
                if t.endswith("Z"):
                    t2 = t[:-1] + "+0000"
                else:
                    t2 = t
                # normalize +09:00 → +0900
                t2 = re.sub(r"([+-]\d{2}):(\d{2})$", r"\1\2", t2)
                try:
                    return datetime.strptime(t2[:26] if "." in t2 else t2, fmt)
                except ValueError:
                    continue
            return datetime.strptime(t[:26] if "." in t else t, fmt).replace(
                tzinfo=JST if "%z" not in fmt else None
            )
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        return None


def days_since(s: str | None) -> int | None:
    dt = parse_dt(s)
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return (datetime.now(JST) - dt.astimezone(JST)).days


def ym_now() -> str:
    return today().strftime("%Y-%m")


def card(
    *,
    item_id: str,
    title: str,
    category: str,
    level: str,
    summary: str,
    cursor_prompt: str,
    detail: str = "",
    source: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": item_id,
        "title": title,
        "category": category,
        "level": level,  # ok | info | warn | attention
        "summary": summary,
        "detail": detail,
        "source": source,
        "cursor_prompt": cursor_prompt.strip(),
        "checked_at": now_iso(),
    }
    if payload:
        out["payload"] = payload
    return out


def eval_energy_cf(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="attention",
            summary="state なし — scripts/jarvis_energy_cf_collect.py を実行",
            cursor_prompt=prompt,
            source=src,
        )
    level = str(data.get("level") or "ok")
    summary = str(data.get("summary") or "データあり")
    detail = str(data.get("detail") or "")
    portal = data.get("portal") or {}
    if portal.get("portalone_credentials") == "missing" and level == "ok":
        # kWh 本収集は未配線でも円ベースなら ok のまま。detail に追記
        detail = (detail + " / " if detail else "") + "ポータルワン認証未設定（円は Zaim）"
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level if level in ("ok", "info", "warn", "attention") else "ok",
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
    )


def eval_etc(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="warn",
            summary="state なし",
            cursor_prompt=prompt,
            source=src,
        )
    if data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="無効化中",
            cursor_prompt=prompt,
            source=src,
        )
    day = today().day
    ym = ym_now()
    a = data.get("last_check_a")
    b = data.get("last_check_b")
    rb = data.get("last_result_b") or {}
    rebate = rb.get("rebate_yen")
    target = rb.get("target_month") or ""
    trips = rb.get("asayu_trip_count")
    rate = rb.get("asayu_rate_pct")
    savings = rb.get("savings_yen")
    ack = data.get("dashboard_ack_target_month")
    has_rebate = rebate is not None and bool(target)
    show_banner = has_rebate and ack != target

    approx_days = None
    if isinstance(trips, int) and trips > 0:
        approx_days = (trips + 1) // 2

    rebate_summary = {
        "target_month": target or None,
        "rebate_yen": rebate,
        "asayu_trip_count": trips,
        "asayu_rate_pct": rate,
        "savings_yen": savings if savings is not None else rebate,
        "approx_days": approx_days,
        "at": rb.get("at"),
        "note": rb.get("note") or "",
        "grant_rule": "利用月の翌月20日にETCマイレージへ還元額付与",
    }
    history = []
    for h in data.get("rebate_history") or []:
        if not isinstance(h, dict):
            continue
        history.append(
            {
                "target_month": h.get("target_month"),
                "rebate_yen": h.get("rebate_yen"),
                "asayu_trip_count": h.get("asayu_trip_count"),
                "asayu_rate_pct": h.get("asayu_rate_pct"),
                "savings_yen": h.get("savings_yen"),
                "at": h.get("at"),
                "note": h.get("note") or "",
            }
        )

    parts: list[str] = []
    if has_rebate and show_banner:
        part = f"{target}分 還元 {rebate:,}円" if isinstance(rebate, int) else f"{target}分 還元 {rebate}"
        if isinstance(trips, int):
            part += f" · 対象 {trips}回"
            if isinstance(rate, int):
                part += f"（約{rate}%）"
            if approx_days is not None:
                part += f" · 目安{approx_days}日分"
        else:
            part += " · 対象回数未取得"
        parts.append(part)
    elif has_rebate and not show_banner:
        parts.append(f"{target}分 確認済 · 次は翌月20日後")
    level = "ok"
    if show_banner and has_rebate:
        level = "info"
    if 1 <= day <= 8 and a != ym:
        level = "warn"
        parts.append(f"ウィンドウA未実施（{ym}）")
    if 19 <= day <= 26 and b != ym:
        level = "attention"
        parts.append(f"ウィンドウB未実施（{ym}）")
    if not parts:
        parts.append(f"B最終 {b or '—'} / A最終 {a or '—'}")

    detail_bits = [str(rb.get("note") or "").strip()]
    if show_banner:
        detail_bits.insert(0, "ダッシュボード /etc で還元サマリを確認できます。")
    detail = "\n".join(x for x in detail_bits if x)[:500]

    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=" · ".join(parts),
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "rebate_summary": rebate_summary,
            "rebate_history": history[:12],
            "dashboard_ack_target_month": ack,
            "show_banner": show_banner,
            # ホーム着地は状況レーンの当該カード（専用 /etc はカード内リンク）
            "href": "/situation?watch=etc_mileage#watch-etc_mileage",
        },
    )


def eval_vpoint(meta: dict) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    cad = load_json(STATE / "vpoint_cadence.json") or {}
    mon = load_json(STATE / "vpoint_monthly.json") or {}
    teiki = load_json(STATE / "teiki_barai_chance.json") or {}
    if cad.get("disabled") and mon.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="無効化中",
            cursor_prompt=prompt,
            source=src,
        )
    bal = cad.get("last_balance_pt")
    actions = [a for a in (cad.get("open_actions") or []) if a.get("status") == "open"]
    rc = mon.get("last_result_c") or {}
    grant = rc.get("grant_summary") if isinstance(rc.get("grant_summary"), dict) else {}
    if not grant and isinstance(mon.get("grant_history"), list) and mon["grant_history"]:
        first = mon["grant_history"][0]
        grant = first if isinstance(first, dict) else {}

    target = str(grant.get("target_month") or rc.get("target_month") or "")
    total_pt = grant.get("total_pt")
    ack = mon.get("dashboard_ack_target_month")
    has_grant = bool(target) and total_pt is not None
    show_banner = has_grant and ack != target
    bc = grant.get("by_cadence") if isinstance(grant.get("by_cadence"), dict) else {}

    parts: list[str] = []
    if has_grant and show_banner:
        part = f"{target}分 +{total_pt:,}pt" if isinstance(total_pt, int) else f"{target}分 +{total_pt}pt"
        if bc:
            part += f" · 月次条件 {bc.get('monthly', 0)}pt · 日次 {bc.get('daily', 0)}pt"
        parts.append(part)
        if grant.get("condition_grants_ok") is False or grant.get("shop_up_ok") is False:
            parts.append("要確認あり")
    elif has_grant and not show_banner:
        parts.append(f"{target}分 確認済 · 次はウィンドウC更新後")
    if bal is not None:
        parts.append(f"残高 {bal:,}pt" if isinstance(bal, int) else f"残高 {bal}")

    teiki_tickets = teiki.get("ticket_count")
    teiki_services = teiki.get("service_count")
    teiki_disabled = bool(teiki.get("disabled"))
    if teiki and not teiki_disabled:
        teiki_bits: list[str] = ["テイチャン"]
        if teiki_services is not None:
            teiki_bits.append(f"{teiki_services}件")
        if teiki_tickets is not None:
            teiki_bits.append(f"抽選券{teiki_tickets}")
        elif teiki.get("enrolled") == "unknown":
            teiki_bits.append("未確認")
        last_draw = teiki.get("last_draw") if isinstance(teiki.get("last_draw"), dict) else None
        if last_draw and last_draw.get("results_summary"):
            teiki_bits.append(f"抽選済 {str(last_draw.get('results_summary'))[:20]}")
        awaiting = [
            s
            for s in (teiki.get("services") or [])
            if isinstance(s, dict) and s.get("status") == "awaiting_first_charge"
        ]
        if awaiting:
            titles = "・".join(str(s.get("title") or s.get("id")) for s in awaiting[:2])
            teiki_bits.append(f"課金待ち:{titles}")
        parts.append(" ".join(teiki_bits))

    if actions:
        short = []
        for a in actions[:4]:
            t = str(a.get("title") or a.get("id") or "").strip()
            aid = str(a.get("id") or "")
            if aid == "eraberu_tokuten" or "選べる特典" in t:
                short.append("選べる特典")
            elif aid == "nisa_eval_band" or "NISA" in t or "評価額" in t:
                short.append("NISA評価額")
            elif aid == "visa_touch_not_id" or "Visa" in t or "iD" in t or "タッチ" in t:
                short.append("Visaタッチ")
            elif aid == "tsumitate_rate_band" or "積立" in t:
                short.append("積立還元帯")
            elif aid == "teiki_barai_chance" or "テイチャン" in t or "定期払い" in t:
                short.append("定期払いチャンス")
            else:
                short.append((t[:12] + "…") if len(t) > 12 else t or aid or "?")
        parts.append(f"要対応{len(actions)}: " + " / ".join(short))
    note = str(rc.get("note") or "")
    if note and not has_grant:
        parts.append(note[:80])

    # ウィンドウC未実施（25日以降）
    now = datetime.now(JST)
    month_now = now.strftime("%Y-%m")
    window_c_pending = now.day >= 25 and mon.get("last_check_c") != month_now and not mon.get(
        "disabled"
    )
    if window_c_pending:
        parts.append(f"ウィンドウC未実施（{month_now}）")

    # 定例が書いた Jarvis 確認リスト
    jarvis_asks = [
        a
        for a in (mon.get("jarvis_asks") or [])
        if isinstance(a, dict) and a.get("level") in ("ask", "suggest")
    ]
    ask_asks = [a for a in jarvis_asks if a.get("level") == "ask"]
    if ask_asks:
        parts.append(f"要対話{len(ask_asks)}")

    level = "ok"
    if show_banner:
        # 未確認の月次サマリはホーム掲載（info 以上）。考察の要確認もこの期間だけ attention
        level = "info"
        if (
            grant.get("condition_grants_ok") is False
            or grant.get("shop_up_ok") is False
            or rc.get("ok") is False
        ):
            level = "attention"
    if actions:
        # cadence の未対応は確認後も状況ウォッチ／ホームに残してよい
        if level in ("ok", "info"):
            level = "warn"
    if window_c_pending and level in ("ok", "info"):
        level = "warn"
    if ask_asks and level in ("ok", "info"):
        level = "warn"
    # 抽選券残は warn（未実施）
    if (
        not teiki_disabled
        and isinstance(teiki_tickets, int)
        and teiki_tickets > 0
        and level in ("ok", "info")
    ):
        level = "warn"
        parts.append("抽選未実施")
    # Olive 実課金待ち（水道など）もホームで気づけるよう warn
    if (
        not teiki_disabled
        and any(
            isinstance(s, dict) and s.get("status") == "awaiting_first_charge"
            for s in (teiki.get("services") or [])
        )
        and level in ("ok", "info")
    ):
        level = "warn"
    if not parts:
        parts.append("データなし")
        level = "warn"

    detail_lines: list[str] = []
    if show_banner:
        detail_lines.append("ダッシュボード /vpoint で付与サマリ（％別・考察）を確認できます。")
        for ins in (grant.get("insights") or [])[:4]:
            detail_lines.append(f"· {ins}")
    if window_c_pending:
        detail_lines.append(
            "定例: `jarvis_vpoint_routine.py --apply --push`（または『Vポイント月次やって』）"
        )
    for a in jarvis_asks[:5]:
        detail_lines.append(f"· [{a.get('level')}] {a.get('text')}")
    if teiki and not teiki_disabled:
        detail_lines.append(
            "テイチャン: "
            f"同意={teiki.get('enrolled')} · サービス={teiki_services} · "
            f"抽選券={teiki_tickets} · 最終確認={teiki.get('last_check_at') or '—'}"
        )
        if isinstance(teiki.get("last_draw"), dict):
            ld = teiki["last_draw"]
            detail_lines.append(
                f"直近抽選: {ld.get('at') or '—'} — {ld.get('results_summary') or ''}"
            )
    action_items: list[dict[str, Any]] = []
    for a in actions:
        aid = str(a.get("id") or "")
        atitle = str(a.get("title") or aid)
        why = str(a.get("why") or "").strip()
        how = str(a.get("how") or "").strip()
        evidence = str(a.get("evidence") or "").strip()
        detail_lines.append(
            f"- [{aid}] {atitle}\n"
            f"  なぜ: {why}\n"
            f"  次: {how}"
            + (f"\n  根拠: {evidence}" if evidence else "")
        )
        action_items.append(
            {
                "date": aid,
                "shop": atitle,
                "proposal": how or why,
                "line": f"{atitle} — {how or why}",
                "kind": "vpoint_open_action",
                "why": why,
                "how": how,
                "evidence": evidence,
            }
        )

    hist = [h for h in (mon.get("grant_history") or []) if isinstance(h, dict)][:12]
    pdca = mon.get("pdca_board") if isinstance(mon.get("pdca_board"), dict) else None
    if pdca:
        nw = len(pdca.get("wins") or [])
        ng = len(pdca.get("gaps") or [])
        parts.append(f"PDCA 良{nw}/要{ng}")
        for n in (pdca.get("next_actions") or [])[:2]:
            detail_lines.append(f"PDCA次: {n.get('title')} → {n.get('how')}")
    teiki_payload = None
    if teiki and not teiki_disabled:
        teiki_payload = {
            "enrolled": teiki.get("enrolled"),
            "service_count": teiki.get("service_count"),
            "ticket_count": teiki.get("ticket_count"),
            "w_chance_tickets": teiki.get("w_chance_tickets"),
            "last_check_at": teiki.get("last_check_at"),
            "last_draw_at": teiki.get("last_draw_at"),
            "last_draw": teiki.get("last_draw"),
            "draw_history": (teiki.get("draw_history") or [])[:6],
            "services": teiki.get("services") or [],
            "interval_days": teiki.get("interval_days"),
            "href": "/vpoint#teiki-barai",
        }
    # 614 年間特典ウォッチ（Olive／Bonvoy）。実額は .jarvis_state（gitignore）由来。失敗しても vpoint を止めない
    card_benefit = None
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import jarvis_card_benefit_watch as _cbw

        if _cbw.state_path().is_file():
            card_benefit = _cbw.compute_from_files()
    except Exception as e:  # noqa: BLE001
        print(f"# card_benefit skipped: {e}", file=sys.stderr)
    payload: dict[str, Any] = {
        "card_benefit": card_benefit,
        "grant_summary": grant or None,
        "grant_history": hist,
        "dashboard_ack_target_month": ack,
        "show_banner": show_banner,
        "href": "/situation?watch=vpoint#watch-vpoint",
        "teiki_barai": teiki_payload,
        "pdca_board": pdca,
    }
    if action_items:
        payload["actions"] = action_items
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=" · ".join(parts),
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload=payload,
    )


def _parse_ymd(s: str) -> date | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def eval_card_debit_watch(meta: dict, data: dict | None) -> dict[str, Any]:
    """Olive Infinite 本線の月次引落。年会費ウォッチとは別。処置は KURASHIFT。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="未設定または無効化中",
            cursor_prompt=prompt,
            source=src,
        )

    alerts = [a for a in (data.get("alerts") or []) if isinstance(a, dict)]
    cards = data.get("cards") if isinstance(data.get("cards"), dict) else {}
    olive = cards.get("olive_infinite") if isinstance(cards.get("olive_infinite"), dict) else {}
    smbc = data.get("smbc_balance_jpy")
    due = str(olive.get("due_date") or "").strip()[:10] or None
    settled = str(data.get("settled_due") or "").strip()[:10] or None
    plan_ready = str(data.get("plan_ready_due") or "").strip()[:10] or None
    ack_due = str(data.get("dashboard_ack_due") or "").strip()[:10] or None

    detail_lines: list[str] = [
        "支払いを確実に行うことは重要です。気づきは Jarvis ダッシュボード、",
        "寄せ・調達の処置は KURASHIFT（/money-ops）で行います。",
        "",
    ]
    if isinstance(smbc, int):
        detail_lines.append(f"SMBC刈谷残高: {smbc:,}円")
    for cid, c in cards.items():
        if not isinstance(c, dict):
            continue
        amt = c.get("amount_jpy")
        amt_s = f"{amt:,}円" if isinstance(amt, int) else "未確定"
        detail_lines.append(
            f"- {c.get('label') or cid}: {amt_s} / 引落 {c.get('due_date') or '—'} "
            f"/ 不足 {c.get('smbc_shortfall') if c.get('smbc_shortfall') is not None else '—'}"
        )
    if settled or plan_ready or ack_due:
        detail_lines.append(
            f"\nライフサイクル: settled={settled or '—'} "
            f"plan_ready={plan_ready or '—'} ack={ack_due or '—'}"
        )

    level = "ok"
    summary = "引落アラートなし（支払い準備は不要）"
    path_q = "/money-ops"
    if settled and due and settled == due:
        level = "ok"
        summary = f"【支払い完了扱い】引落日 {due} は settled（アラート解除）"
        path_q = f"/money-ops?due={due}&card=olive_infinite"
    elif alerts:
        top = alerts[0]
        level = "warn" if top.get("level") == "warn" else "attention"
        summary = f"【支払い準備】{top.get('label')}: {top.get('reason')}"
        path_q = str(top.get("href") or path_q)
        detail_lines.append("\n【アラート】")
        for a in alerts:
            detail_lines.append(f"- [{a.get('level')}] {a.get('label')}: {a.get('reason')}")
    elif olive.get("notice_date"):
        summary = (
            f"【支払い準備】Infinite 通知あり"
            f"（金額{'未確定' if olive.get('amount_pending') else '確定'}・引落 {olive.get('due_date') or '—'}）"
        )
        level = "attention"
        need = olive.get("amount_jpy")
        path_q = f"/money-ops?due={due or ''}&need={need or ''}&card=olive_infinite"

    kurashift_base = (
        os.environ.get("JARVIS_KURASHIFT_URL")
        or os.environ.get("NEXT_PUBLIC_KURASHIFT_URL")
        or "https://jarvis-trade-desk.vercel.app"
    ).rstrip("/")
    if path_q.startswith("http"):
        action_url = path_q
    else:
        action_url = f"{kurashift_base}{path_q if path_q.startswith('/') else '/' + path_q}"

    emphasize = level in ("warn", "attention")
    acked = bool(due and ack_due and due == ack_due)
    show_banner = emphasize and not acked
    actions: list[dict[str, Any]] = []
    if emphasize:
        actions = [
            {
                "date": str(olive.get("due_date") or ""),
                "shop": "KURASHIFT",
                "proposal": "資金移動オペで寄せ計画を作る（自動振込なし）",
                "line": "KURASHIFT /money-ops — 寄せ計画・調達ラダー",
                "kind": "card_debit_kurashift",
            },
            {
                "date": "",
                "shop": "Vpass",
                "proposal": "金額未確定なら Vpass Web 取得（--fetch-vpass）またはメール金額表示ON／手動 --set",
                "line": "Vpass — お支払い金額を確定（金額把握本線）",
                "kind": "card_debit_vpass",
            },
            {
                "date": "",
                "shop": "Vpass設定",
                "proposal": "再発防止: お支払い金額の確定メールに金額を表示する設定をON",
                "line": "Vpass — メール金額表示（任意・再発防止）",
                "kind": "card_debit_mail_amount_on",
            },
        ]

    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload={
            "alerts": alerts,
            "olive_infinite": olive or None,
            "smbc_balance_jpy": smbc,
            "due_date": due,
            "settled_due": settled,
            "plan_ready_due": plan_ready,
            "dashboard_ack_due": ack_due,
            "href": action_url,
            "action_url": action_url,
            "kurashift_path": path_q,
            "pin_home_top": show_banner,
            "pin_top": emphasize,
            "show_banner": show_banner,
            "never_dismiss_lightly": True,
            "emphasis": "payment_duty",
            "actions": actions,
        },
    )


def eval_card_annual_fee(meta: dict, data: dict | None) -> dict[str, Any]:
    """Olive / 単体PP の年会費ウォッチ（二重会員・有効期限退会・期限前を強調）。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="未設定または無効化中",
            cursor_prompt=prompt,
            source=src,
        )

    cards = [c for c in (data.get("cards") or []) if isinstance(c, dict)]
    inv = data.get("investigation") if isinstance(data.get("investigation"), dict) else {}
    lessons = data.get("lessons") if isinstance(data.get("lessons"), dict) else {}
    today = datetime.now(JST).date()

    parts: list[str] = []
    detail_lines: list[str] = []
    actions: list[dict[str, Any]] = []
    level = "info"
    attention = False
    fee_bearing_active = 0
    risk_flags: list[str] = []

    cancelled_prefixes = ("cancelled", "cancel_done", "closed")

    for c in cards:
        label = str(c.get("label") or c.get("id") or "カード")
        status = str(c.get("status") or "")
        cancel_mode = str(c.get("cancel_mode") or "")
        fee = c.get("annual_fee_yen")
        last_d = str(c.get("last_fee_date") or "") or "—"
        next_d = str(c.get("next_fee_date") or "") or "—"
        deadline = str(c.get("cancel_deadline_to_skip_next") or "") or "—"
        last_yen = c.get("last_fee_yen")
        is_cancelled = status.lower().startswith(cancelled_prefixes)
        parts.append(f"{label}: {status}")
        fee_line = (
            f"- 年会費: {fee:,}円"
            if isinstance(fee, int)
            else f"- 年会費: {fee}"
        )
        last_line = f"- 直近請求: {last_d}"
        if isinstance(last_yen, int):
            last_line += f" / {last_yen:,}円"
        detail_lines.append(
            "\n".join(
                [
                    f"【{label}】",
                    f"- 状態: {status}",
                    fee_line,
                    last_line,
                    f"- 次回見込み: {next_d}",
                    f"- 次回回避の解約期限: {deadline}",
                ]
            )
        )
        if cancel_mode:
            detail_lines.append(f"- 退会モード: {cancel_mode}")
        if c.get("waiver_notes"):
            detail_lines.append(f"- 無料化メモ: {c.get('waiver_notes')}")
        for ev in (c.get("evidence") or [])[:4]:
            detail_lines.append(f"  · {ev}")
        for a in c.get("actions") or []:
            actions.append(
                {
                    "date": str(c.get("id") or ""),
                    "shop": label,
                    "proposal": str(a),
                    "line": f"{label} — {a}",
                    "kind": "card_annual_fee_action",
                }
            )

        # 課金対象として残っているか
        if not is_cancelled and isinstance(fee, int) and fee >= 10000:
            if "有効期限" in cancel_mode or status in (
                "active",
                "active_charged",
                "cancel_at_expiry_pending",
                "fee_notice_aug2_zaim_pending",
            ):
                fee_bearing_active += 1

        # 有効期限退会＝まだ会員（完了扱いしない）
        if (not is_cancelled) and (
            "有効期限" in cancel_mode or status == "cancel_at_expiry_pending"
        ):
            attention = True
            level = "warn"
            risk_flags.append(f"{label}: 有効期限退会中＝年会費リスク継続")
            actions.append(
                {
                    "date": str(c.get("id") or ""),
                    "shop": label,
                    "proposal": "即時退会へ切り替え（有効期限退会のままでは年会費がかかりうる）",
                    "line": f"{label} — 即時退会へ切り替え（有効期限退会のままでは年会費がかかりうる）",
                    "kind": "card_annual_fee_guard",
                }
            )

        # 解約期限・次回請求のカウントダウン（高額は早めに）
        fee_yen = fee if isinstance(fee, int) else 0
        warn_days = 180 if fee_yen >= 30000 else 120
        atten_days = 90 if fee_yen >= 30000 else 60
        try:
            if last_d and last_d != "—":
                ld = _parse_ymd(last_d)
                if ld and 0 <= (today - ld).days <= 90 and not is_cancelled:
                    attention = True
            if next_d and next_d != "—":
                nd = _parse_ymd(next_d)
                if nd:
                    days = (nd - today).days
                    if 0 <= days <= atten_days:
                        attention = True
                        level = "warn"
                        risk_flags.append(f"{label}: 次回年会費まであと{days}日")
                    elif 0 <= days <= warn_days:
                        attention = True
                        risk_flags.append(f"{label}: 次回年会費まであと{days}日")
            if deadline and deadline != "—":
                dd = _parse_ymd(deadline)
                if dd:
                    days = (dd - today).days
                    if 0 <= days <= atten_days:
                        attention = True
                        level = "warn"
                        risk_flags.append(f"{label}: 次回回避の解約期限まであと{days}日")
                    elif 0 <= days <= warn_days:
                        attention = True
                        risk_flags.append(f"{label}: 次回回避の解約期限まであと{days}日")
                    elif days < 0 and not is_cancelled:
                        attention = True
                        level = "warn"
                        risk_flags.append(f"{label}: 解約期限超過（次回年会費確定の可能性）")
        except Exception:
            pass

        if status in ("active_charged", "cancel_at_expiry_pending"):
            attention = True

    # 二重会員（高額年会費が2枚以上アクティブ）
    if fee_bearing_active >= 2:
        attention = True
        level = "warn"
        risk_flags.append(
            f"高額年会費カードが{fee_bearing_active}枚並行（二重課金リスク）"
        )
        actions.insert(
            0,
            {
                "date": "dual",
                "shop": "カード年会費ガード",
                "proposal": "捨てるカードは即時退会。有効期限退会は明示同意があるときだけ",
                "line": "カード年会費ガード — 捨てるカードは即時退会。有効期限退会は明示同意があるときだけ",
                "kind": "card_annual_fee_guard",
            },
        )

    if risk_flags:
        detail_lines.append("\n【リスク】\n" + "\n".join(f"- {x}" for x in risk_flags))

    if lessons.get("summary"):
        detail_lines.append(f"\n【教訓】\n{lessons.get('summary')}")

    if inv.get("verdict"):
        detail_lines.append(f"\n【調査結論】\n{inv.get('verdict')}")
    for w in (inv.get("why_charged") or [])[:5]:
        detail_lines.append(f"- 原因: {w}")
    for a in (inv.get("avoidance") or [])[:5]:
        detail_lines.append(f"- 回避策: {a}")

    if attention and level == "info":
        level = "attention"

    summary = " · ".join(parts) if parts else "カード情報なし"
    if risk_flags:
        summary = "⚠️ " + " / ".join(risk_flags[:2])
    elif inv.get("verdict"):
        summary = str(inv["verdict"])[:160]

    payload: dict[str, Any] = {
        "cards": cards,
        "investigation": inv or None,
        "lessons": lessons or None,
        "risk_flags": risk_flags,
        "href": "/situation?watch=card_annual_fee#watch-card_annual_fee",
    }
    if actions:
        payload["actions"] = actions

    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload=payload,
    )


def eval_rent_step(meta: dict) -> dict[str, Any]:
    """Grandole 入居1年 +4,000 の月次確認（ETC/Vポイント同型バナー）。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    # 当月未実行なら自動ビルド
    st0 = load_json(STATE / "rent_step_monthly.json") or {}
    config_error = ""
    if not st0.get("disabled"):
        ym_now = datetime.now(JST).strftime("%Y-%m")
        if st0.get("last_check") != ym_now:
            script = REPO / "scripts" / "jarvis_rent_step_monthly_check.py"
            py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
            exe = str(py) if py.is_file() else sys.executable
            try:
                import subprocess

                proc = subprocess.run(
                    [exe, str(script), "--build-only"],
                    cwd=str(REPO),
                    capture_output=True,
                    text=True,
                    timeout=90,
                    check=False,
                )
                # 2 = 非公開の設定ファイルが読めない（jarvis_private_config.EXIT_CODE）
                if proc.returncode == 2:
                    config_error = (proc.stderr or "").strip()[-200:]
            except Exception as e:
                print(f"# rent_step auto-build skipped: {e}", file=sys.stderr)

    mon = load_json(STATE / "rent_step_monthly.json") or {}
    if mon.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="無効化中",
            cursor_prompt=prompt,
            source=src,
        )
    lr = mon.get("last_result") or {}
    summary = lr.get("summary") if isinstance(lr.get("summary"), dict) else {}
    target = str(lr.get("target_month") or "")
    ack = mon.get("dashboard_ack_target_month")
    actionable = bool(summary.get("actionable"))
    has = bool(target) and (
        actionable
        or int(summary.get("overdue_count") or 0) > 0
        or int(summary.get("changed_count") or 0) > 0
        or int(summary.get("deposit_mismatch_count") or 0) > 0
        or int(summary.get("aggregate_need_count") or 0) > 0
        or int(summary.get("follow_count") or 0) > 0
        or int((lr.get("follow_drafts") or {}).get("follow_count") or 0) > 0
    )
    show_banner = has and ack != target

    parts: list[str] = []
    follow = lr.get("follow_drafts") if isinstance(lr.get("follow_drafts"), dict) else {}
    if show_banner:
        parts.append(
            f"{target} · 未反映{summary.get('overdue_count', 0)}"
            f" · 様子見{summary.get('grace_count', 0)}"
            f" · 入金差{summary.get('deposit_mismatch_count', 0)}"
            f" · 入金様子見{follow.get('watch_count', summary.get('follow_watch_count', 0))}"
            f" · フォロー下書き{follow.get('draft_count', summary.get('follow_draft_count', 0))}"
        )
        for d in (follow.get("drafts") or [])[:2]:
            parts.append(f"下書き {d.get('manager')} {d.get('item_count')}件")
        for row in (summary.get("grace") or [])[:2]:
            parts.append(f"様子見 {row.get('label')}")
        for row in (summary.get("deposit_mismatch") or [])[:2]:
            parts.append(f"入金差 {row.get('label')}")
        for row in (summary.get("overdue") or [])[:2]:
            parts.append(f"未反映 {row.get('label')}")
    elif has and not show_banner:
        parts.append(f"{target}分 確認済 · 次は翌月更新後")
    else:
        parts.append(
            f"OK {summary.get('ok_count', 0)} · 不明 {summary.get('unknown_count', 0)}"
            if summary
            else "データなし"
        )

    level = "ok"
    if show_banner:
        level = "info"
        if (
            int(summary.get("overdue_count") or 0) > 0
            or int(summary.get("changed_count") or 0) > 0
            or int(summary.get("deposit_mismatch_count") or 0) > 0
            or int(summary.get("aggregate_need_count") or 0) > 0
            or int(follow.get("follow_count") or 0) > 0
        ):
            level = "attention"
        elif int(summary.get("upcoming_count") or 0) > 0:
            level = "warn"
    if not parts:
        parts.append("データなし")
        level = "warn"

    detail_lines: list[str] = []
    if show_banner:
        detail_lines.append(
            "ダッシュボード /rent-step で号室入金・フォロー下書きを確認できます。"
        )
        for d in (follow.get("drafts") or [])[:5]:
            detail_lines.append(
                f"· 下書き {d.get('manager')}: {d.get('subject')}（{d.get('item_count')}件）"
            )
        for row in (summary.get("overdue") or [])[:4]:
            detail_lines.append(f"· 未反映 {row.get('label')}: {row.get('reason')}")
        for row in (summary.get("deposit_mismatch") or [])[:4]:
            detail_lines.append(f"· 入金差 {row.get('label')}: {row.get('reason')}")
        for row in (summary.get("aggregates_need") or [])[:4]:
            detail_lines.append(
                f"· 合算 {row.get('title')}: gap={row.get('gap_yen')} → {row.get('memo_key')}"
            )
        for row in (summary.get("upcoming") or [])[:3]:
            detail_lines.append(f"· まもなく {row.get('label')}: {row.get('reason')}")

    hist = [h for h in (mon.get("change_history") or []) if isinstance(h, dict)][:20]
    payload = {
        "rent_summary": summary,
        "units": lr.get("units") or [],
        "aggregates": lr.get("aggregates") or [],
        "follow_drafts": follow,
        "change_history": hist,
        "dashboard_ack_target_month": ack,
        "show_banner": show_banner,
        "href": "/situation?watch=rent_step#watch-rent_step",
        "target_month": target,
        "grant_rule": lr.get("grant_rule"),
        "note": lr.get("note"),
        "delta_yen": lr.get("delta_yen") or 4000,
    }
    out = card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=" · ".join(parts),
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload=payload,
    )
    if config_error:
        # 画面の中身（前回の結果）は残し、今月分でないことを見出しで示す
        out["level"] = "warn"
        out["summary"] = "今月分を作れていません（非公開の設定ファイルが読めない）· 表示は前回分"
        out["detail"] = config_error
    return out


def eval_line_export(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info" if data and data.get("disabled") else "warn",
            summary="無効化中" if data and data.get("disabled") else "state なし",
            cursor_prompt=prompt,
            source=src,
        )
    routes = data.get("routes") or {}
    ask: list[str] = []
    suggest: list[str] = []
    for rid, r in routes.items():
        days = days_since(r.get("last_import_at"))
        if days is None:
            ask.append(rid)
            continue
        if days >= 30:
            ask.append(f"{rid}({days}日)")
        elif days >= 14:
            suggest.append(f"{rid}({days}日)")
    level = "ok"
    parts = [f"ルート {len(routes)}"]
    if suggest:
        level = "warn"
        parts.append(f"suggest {len(suggest)}")
    if ask:
        level = "attention"
        parts.append(f"ask {len(ask)}")
    if not ask and not suggest:
        parts.append("経過良好")
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=" · ".join(parts),
        detail="ask: " + ", ".join(ask[:6]) + (("; suggest: " + ", ".join(suggest[:6])) if suggest else ""),
        cursor_prompt=prompt,
        source=src,
    )


WESTUDY_STALE_DAYS = 2


def _westudy_state_age_days(iso: Any, now: datetime | None = None) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - dt).total_seconds() / 86400


def eval_westudy(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="warn",
            summary="state なし",
            cursor_prompt=prompt,
            source=src,
        )
    if data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="無効化中（安定済）",
            cursor_prompt=prompt,
            source=src,
        )
    conc = data.get("last_conclusion") or "—"
    succ = data.get("consecutive_successes") or 0
    need = data.get("success_needed") or 2
    level = "ok" if conc == "success" else "attention"
    # state が古いまま「failure」を出し続けない（2026-11-28: 11/22 の失敗が6日残り、GHA は毎日成功だった）
    age_days = _westudy_state_age_days(data.get("last_checked_at"))
    if conc != "success" and age_days is not None and age_days > WESTUDY_STALE_DAYS:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="warn",
            summary=f"点検が {age_days:.0f} 日止まっている（最後の記録は {conc}）· 最新の run は未確認",
            detail="jarvis_westudy_weekly_check.py --mark-checked で更新",
            cursor_prompt=prompt,
            source=src,
        )
    if conc == "success" and succ < need:
        level = "info"
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=f"{conc} · 連続成功 {succ}/{need}",
        detail=str(data.get("last_result_note") or "")[:200],
        cursor_prompt=prompt,
        source=src,
    )


def eval_mobile_plan(meta: dict, data: dict | None) -> dict[str, Any]:
    """携帯プラン乗り換え（Zaim 月額・オプション・次回乗り換えリマインド）。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="未設定または無効化中（scripts/jarvis_mobile_plan_check.py）",
            cursor_prompt=prompt,
            source=src,
        )
    level = str(data.get("level") or "ok")
    summary = str(data.get("summary") or "—")
    detail = str(data.get("detail") or "")
    if not detail:
        bits = [
            f"キャリア: {data.get('carrier') or '—'}",
            f"次回乗り換え: {data.get('next_switch_date') or '—'} → {data.get('next_switch_to') or '—'}",
            f"残り日数: {data.get('days_to_switch') if data.get('days_to_switch') is not None else '—'}",
            f"比較月: {data.get('compare_month') or '—'} / {data.get('compare_yen') or '—'}円",
        ]
        for n in data.get("special_notes") or []:
            bits.append(f"特記: {n}")
        detail = "\n".join(bits)
    pin_top = bool(data.get("pin_top"))
    show_banner = bool(data.get("show_banner")) or pin_top or level in (
        "warn",
        "attention",
    )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level if level in ("ok", "info", "warn", "attention") else "ok",
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "next_switch_date": data.get("next_switch_date"),
            "next_switch_to": data.get("next_switch_to"),
            "days_to_switch": data.get("days_to_switch"),
            "pin_top": pin_top,
            "show_banner": show_banner,
            "special_note": (data.get("special_notes") or [None])[0],
            "compare_month": data.get("compare_month"),
            "compare_yen": data.get("compare_yen"),
            "open_options": data.get("open_options") or [],
            "missing_credentials": data.get("missing_credentials") or [],
        },
    )


def eval_glucon_report(meta: dict, data: dict | None) -> dict[str, Any]:
    """グルコン提出期限（開催日−10日）。期限7日以内かつ未投稿なら warn。
    ホームお知らせ（show_banner）は残り3日以内／超過のみ。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="未設定または無効化中",
            cursor_prompt=prompt,
            source=src,
        )
    level = str(data.get("level") or "ok")
    summary = str(data.get("summary") or "—")
    days = data.get("days_until_deadline")
    try:
        days_i = int(days) if days is not None else None
    except (TypeError, ValueError):
        days_i = None
    detail = "\n".join(
        [
            f"開催: {data.get('glucon_date') or '—'}",
            f"提出期限: {data.get('report_deadline') or '—'}",
            f"残り日数: {days if days is not None else '—'}",
            f"活動: {data.get('activity_status') or '—'}",
            f"成果: {data.get('result_status') or '—'}",
            "Dashboard: /glucon",
        ]
    )
    # ホーム: 3日以内 or 超過。状況ウォッチ本体は従来どおり warn(≤7)
    show_banner = level == "attention" or (
        level == "warn" and days_i is not None and days_i <= 3
    )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level if level in ("ok", "info", "warn", "attention") else "ok",
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "href": "/glucon",
            "glucon_date": data.get("glucon_date"),
            "report_deadline": data.get("report_deadline"),
            "period_key": data.get("period_key"),
            "days_until_deadline": days_i,
            "show_banner": show_banner,
        },
    )


def eval_quiet_edge_due(meta: dict, data: dict | None) -> dict[str, Any]:
    """Quiet Edge 次回治療。残り3日以内で warn＋ホームお知らせ。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "health",
            level="info",
            summary="未設定または無効化中",
            cursor_prompt=prompt,
            source=src,
        )
    level = str(data.get("level") or "ok")
    summary = str(data.get("summary") or "—")
    days = data.get("days_until")
    detail = "\n".join(
        [
            f"回: {data.get('label') or data.get('session_no') or '—'}",
            f"日程: {data.get('scheduled_at_jst') or data.get('scheduled_at') or '未定'}",
            f"残り日数: {days if days is not None else '—'}",
            "Dashboard: /quiet-edge",
        ]
    )
    show_banner = level in ("warn", "attention")
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "health",
        level=level if level in ("ok", "info", "warn", "attention") else "ok",
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "href": "/quiet-edge",
            "session_no": data.get("session_no"),
            "days_until": days,
            "show_banner": show_banner,
        },
    )


def eval_kanji_ops(meta: dict, data: dict | None) -> dict[str, Any]:
    """飲み会幹事: 開催後レポート期限・次回イベント立ち上げ。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="未設定または無効化中",
            cursor_prompt=prompt,
            source=src,
        )
    today_d = today()
    level = "ok"
    bits: list[str] = []

    cur = data.get("current_event") or {}
    nxt = data.get("next_event") or {}
    report_deadline = cur.get("report_deadline")
    report_status = str(cur.get("report_status") or "")
    if report_deadline and report_status not in ("done", "submitted", "na"):
        try:
            dl = date.fromisoformat(str(report_deadline)[:10])
            days = (dl - today_d).days
            bits.append(f"レポート期限: {dl.isoformat()}（残り{days}日） status={report_status}")
            if days < 0:
                level = "attention"
                bits.append("レポート期限超過")
            elif days <= 14:
                level = "warn" if level == "ok" else level
                bits.append("レポート提出フォロー推奨")
        except ValueError:
            bits.append(f"レポート期限パース不可: {report_deadline}")

    setup_deadline = nxt.get("setup_deadline")
    nxt_status = str(nxt.get("status") or "")
    if setup_deadline and nxt_status not in ("done", "cancelled"):
        try:
            sd = date.fromisoformat(str(setup_deadline)[:10])
            days_s = (sd - today_d).days
            bits.append(
                f"次回: {nxt.get('name') or '—'} 立ち上げ目安 {sd.isoformat()}（残り{days_s}日）"
            )
            if days_s <= 30 and nxt_status in ("", "not_started"):
                if level == "ok":
                    level = "info"
                bits.append("次回イベントの立ち上げ検討")
        except ValueError:
            pass

    if not bits:
        bits.append(str(data.get("summary") or "幹事オペ問題なし"))

    summary = "／".join(bits[:2])
    detail = "\n".join(
        [
            f"直近: {cur.get('name') or '—'}（{cur.get('held_on') or '—'}）",
            f"次回: {nxt.get('name') or '—'}（{nxt.get('target_month') or '—'}）",
            *bits,
            "Dashboard: /kanji",
            "マニュアル: 01_運営サポート/飲み会幹事/00_幹事標準マニュアル.md",
        ]
    )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "href": "/kanji",
            "report_deadline": report_deadline,
            "show_banner": level in ("warn", "attention"),
        },
    )


def eval_grandole_201_aircon(meta: dict, data: dict | None) -> dict[str, Any]:
    """志賀本通Ⅰ 201 エアコン故障・修理フォロー。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled") or data.get("status") == "resolved":
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "properties",
            level="ok",
            summary="対応完了または無効化中",
            cursor_prompt=prompt,
            source=src,
        )
    status = str(data.get("status") or "")
    show_banner = True
    if status == "reply_received":
        level = "warn"
        summary = "【至急】関係者より新着返信あり！現地立ち会い・修理調整を行ってください"
    elif status == "waiting_contractor_reply":
        level = "attention"
        summary = "【要フォロー】マルショウ石井様からの日程返信待ち（ミニテック林様へ一次連絡済）"
    elif status == "repair_done_interim":
        level = "info"
        show_banner = False
        summary = "修理完了（暫定）／将来交換要・林さん報告済"
    else:
        level = "attention"
        summary = f"エアコン故障対応中（status={status}）"

    detail_lines = [
        f"物件: {data.get('property', 'Grandole志賀本通Ⅰ 201号室')}",
        f"事象: {data.get('issue', 'エラー9-4・水漏れ再発')}",
        "施工業者: マルショウ 石井章示 様",
        "管理会社: ミニテック大曽根支店 林 友貴 様",
    ]
    if data.get("notes"):
        detail_lines.append(f"メモ: {data['notes']}")
    if data.get("notion_task_url"):
        detail_lines.append(f"Notion: {data['notion_task_url']}")

    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "properties",
        level=level,
        summary=summary,
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload={
            "href": "https://app.notion.com/p/Grandole-I-201-3d3f6bbe5a76817cbab4f351deeab602",
            "show_banner": show_banner,
            "status": status,
            "never_archive": status not in ("repair_done_interim", "resolved"),
        },
    )


def count_today_thread_headings() -> int:
    base = OPENCHAT_MD_GLOB
    if not base.is_dir():
        return -1
    today_s = today().strftime("%Y/%m/%d")
    pat = re.compile(rf"^### {re.escape(today_s)}.*【スレッド】", re.M)
    n = 0
    for md in base.glob("*/5.やり取り.md"):
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        n += len(pat.findall(text))
    return n


def eval_openchat(meta: dict) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    data = load_json(WATCH_STATUS)
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="warn",
            summary="常時監視 status なし",
            cursor_prompt=prompt,
            source=src,
        )
    state = data.get("state") or "—"
    hb_days = days_since(data.get("heartbeat_at"))
    err = str(data.get("last_write_error") or "").strip()
    threads_today = count_today_thread_headings()
    parts = [f"launchd {state}"]
    if hb_days is not None:
        parts.append(f"heartbeat {hb_days}日前" if hb_days else "heartbeat 直近")
    if threads_today >= 0:
        parts.append(f"今日【スレッド】{threads_today}件")
    level = "ok"
    if state != "running":
        level = "attention"
    elif hb_days is not None and hb_days >= 1:
        level = "warn"
    if err:
        level = "attention"
        parts.append("書込エラーあり")
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=" · ".join(parts),
        detail=(err[:300] if err else ""),
        cursor_prompt=prompt,
        source=src,
    )


def eval_square(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="state なし",
            cursor_prompt=prompt,
            source=src,
        )
    if data.get("structural_limit"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="warn",
            summary="構造限界フラグ ON",
            detail=str(data.get("structural_limit_note") or "")[:300],
            cursor_prompt=prompt,
            source=src,
        )
    last_ok = (data.get("last_ok") or {}).get("at") or data.get("last_probe_at")
    d = days_since(last_ok)
    level = "ok"
    if d is None:
        level = "info"
        summary = "最終OK不明"
    elif d > 30:
        level = "info"
        summary = f"最終OK {d}日前（週次任意）"
    else:
        summary = f"最終OK {d}日前 · probe OK"
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        cursor_prompt=prompt,
        source=src,
    )


def eval_chrline(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="state なし",
            cursor_prompt=prompt,
            source=src,
        )
    ver = (data.get("installed") or {}).get("package_version") or "—"
    upd = bool(data.get("update_available"))
    level = "attention" if upd else "ok"
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=f"v{ver}" + (" · 更新あり" if upd else " · 最新"),
        cursor_prompt=prompt,
        source=src,
    )


def eval_car_loan(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data or data.get("disabled"):
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="無効 or state なし",
            cursor_prompt=prompt,
            source=src,
        )
    apps = data.get("applications") or []
    done = [a for a in apps if a.get("status") == "contract_completed"]
    funding = data.get("funding_setup") or {}
    vehicle = data.get("target_vehicle") or "車両"
    if done:
        fund_st = funding.get("status") or "—"
        level = "warn" if fund_st == "pending" else "ok"
        summary = f"{vehicle} · 契約完了 · funding={fund_st}"
    else:
        level = "info"
        statuses = ", ".join(sorted({str(a.get("status")) for a in apps})) or "申請なし"
        summary = f"{vehicle} · {statuses}"
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail=str(funding.get("note") or "")[:200],
        cursor_prompt=prompt,
        source=src,
    )


def eval_sbi(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="state なし",
            cursor_prompt=prompt,
            source=src,
        )
    cl = data.get("checklist") or {}
    labels = {
        "nisa_eval_100man": "NISA評価額100万帯",
        "nisa_eval_200man": "NISA評価額200万帯（資産特典+0.5%）",
        "credit_tsumitate_rate_actual": "クレカ積立還元（実績1%／6%未達）",
        "cvs_rail_note": "コンビニ等の決済レール（iD優勢＝高還元対象外）",
    }
    follow: list[tuple[str, str, str]] = []
    for k, v in cl.items():
        st = str((v or {}).get("status") or "")
        if st in ("ok", "ok_user_confirmed", "ordered"):
            continue
        note = str((v or {}).get("note") or "")
        follow.append((k, st, note))
    level = "ok" if not follow else "warn"
    if any(
        "id_dominant" in st or "1pct" in st or st == "confirm"
        for _, st, _ in follow
    ):
        level = "warn"

    action_items: list[dict[str, Any]] = []
    detail_lines: list[str] = []
    short: list[str] = []
    for k, st, note in follow:
        label = labels.get(k, k)
        short.append(label.split("（")[0][:14])
        detail_lines.append(f"- [{k}] {label}\n  状態: {st}\n  メモ: {note}")
        action_items.append(
            {
                "date": k,
                "shop": label,
                "proposal": note or st,
                "line": f"{label} — {note or st}",
                "kind": "sbi_vpoint_follow",
            }
        )

    summary = (
        f"要フォロー {len(follow)}/{len(cl)}: " + " / ".join(short[:4])
        if follow
        else f"チェック {len(cl)} 項目OK寄り"
    )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload={"actions": action_items} if action_items else None,
    )


def eval_night_triage(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="warn",
            summary="queue なし",
            cursor_prompt=prompt,
            source=src,
        )
    items = data.get("items") or []
    pending = sum(
        1 for i in items if i.get("status") == "pending" and i.get("kind") != "activity"
    )
    upd = data.get("updated_at")
    d = days_since(upd)
    level = "ok"
    if pending >= 5:
        level = "warn"
    if pending >= 10:
        level = "attention"
    if d is not None and d >= 2:
        level = "attention" if level == "ok" else level
    parts = [f"pending {pending}", f"更新 {upd or '—'}"[:22]]
    if d is not None and d >= 1:
        parts.append(f"{d}日前")
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=" · ".join(parts),
        cursor_prompt=prompt,
        source=src,
    )


def eval_airwallet_banks(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "finance",
            level="info",
            summary="未調査 — jarvis_airwallet_banks_weekly.py を実行",
            detail="≤10万かつ紐づけ可ならエアウォレット優先。週次で公式一覧を取る。",
            cursor_prompt=prompt,
            source=src,
        )
    level = str(data.get("level") or "ok")
    if level not in ("ok", "info", "warn", "attention"):
        level = "ok"
    newly = data.get("newly_supported_household") or []
    detail = str(data.get("detail") or "")
    if newly:
        detail = (
            "【新規対応】\n"
            + "\n".join(f"- {x.get('label')}" for x in newly if isinstance(x, dict))
            + ("\n\n" + detail if detail else "")
        )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "finance",
        level=level,
        summary=str(data.get("summary") or "データあり"),
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "href": data.get("href") or "/money-ops",
            "official_count": data.get("official_count"),
            "prefer_airwallet_max_jpy": data.get("prefer_airwallet_max_jpy"),
            "newly_supported_household": newly,
        },
    )


def eval_zaim_quality(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    weekly = load_json(STATE / "zaim_csv_weekly.json")
    bank = load_json(STATE / "zaim_bank_sync.json")
    weekly_note = ""
    if weekly and weekly.get("last_ok") is False and weekly.get("last_error"):
        weekly_note = (
            f"／CSV週次失敗: {str(weekly.get('last_error'))[:80]} "
            "→ zaim_budget_apply.py --login のち zaim_csv_weekly_runner.sh"
        )
    elif weekly and weekly.get("last_success_at"):
        weekly_note = f"／CSV週次成功 {str(weekly.get('last_success_at'))[:16]}"

    bank_note = ""
    bank_detail = ""
    bank_level = "ok"
    if bank:
        bank_level = str(bank.get("level") or "ok")
        bank_note = f"／銀行連携: {str(bank.get('summary') or '')[:100]}"
        parts = []
        if bank.get("detail"):
            parts.append("【銀行・カード連携】\n" + str(bank.get("detail")))
        steps = bank.get("phase1_steps") or []
        if steps and bank_level in ("attention", "warn"):
            parts.append("【手動更新 Phase1】\n" + "\n".join(f"- {s}" for s in steps[:8]))
        bank_detail = "\n\n".join(parts)

    if not data:
        level = "warn"
        if bank_level in ("attention", "warn"):
            level = "warn" if bank_level == "warn" else "attention"
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level=level,
            summary="state なし — jarvis_zaim_quality_check.py を実行" + weekly_note + bank_note,
            detail=bank_detail or None,
            cursor_prompt=prompt,
            source=src,
            payload={
                "bank_sync": {
                    "level": bank.get("level") if bank else None,
                    "summary": bank.get("summary") if bank else None,
                    "updated_at": bank.get("updated_at") if bank else None,
                    "csv_max_date": bank.get("csv_max_date") if bank else None,
                    "ok_n": len(bank.get("ok") or []) if bank else 0,
                    "stale": (bank.get("stale") or [])[:20] if bank else [],
                    "missing": (bank.get("missing") or [])[:20] if bank else [],
                    "unlinkable_n": len(bank.get("unlinkable") or []) if bank else 0,
                }
                if bank
                else None,
                "csv_weekly": {
                    "last_ok": weekly.get("last_ok"),
                    "last_success_at": weekly.get("last_success_at"),
                    "last_error": (str(weekly.get("last_error") or "")[:120] or None),
                    "updated_at": weekly.get("updated_at"),
                }
                if weekly
                else None,
            },
        )
    level = str(data.get("level") or "ok")
    if level not in ("ok", "info", "warn", "attention"):
        level = "ok"
    if weekly and weekly.get("last_ok") is False and level == "ok":
        level = "warn"
    if bank_level == "warn" and level in ("ok", "info"):
        level = "warn"
    elif bank_level == "attention" and level in ("ok", "info"):
        level = "attention"
    action_items = data.get("action_items") or []
    if not action_items and data.get("samples"):
        for s in data.get("samples") or []:
            if not (s.get("both_include") or s.get("action") or s.get("viewpoint") in (
                "both_include",
                "both_exclude",
                "amazon",
                "must_include",
            )):
                continue
            act = s.get("action") if isinstance(s.get("action"), dict) else {}
            date = str(act.get("date") or s.get("date") or "")
            shop = str(act.get("shop") or s.get("shop") or "")
            try:
                amount = float(act.get("amount") or s.get("smart_yen") or s.get("card_yen") or 0)
            except (TypeError, ValueError):
                amount = 0.0
            proposal = str(s.get("proposal") or "").strip()
            line = f"{date} / {shop} / ¥{amount:,.0f}"
            if proposal:
                line = f"{line} / {proposal}"
            action_items.append(
                {
                    "date": date,
                    "shop": shop,
                    "amount": amount,
                    "proposal": proposal,
                    "kind": s.get("viewpoint") or "",
                    "line": line,
                    "action": act or None,
                }
            )
    action_lines = data.get("action_lines") or [a.get("line") for a in action_items if a.get("line")]
    detail = str(data.get("detail") or "")
    if action_lines and "要対応:" not in detail:
        detail = (
            "要対応:\n"
            + "\n".join(f"- {ln}" for ln in action_lines[:20])
            + (("\n" + detail) if detail else "")
        )
    if bank_detail:
        detail = (detail + "\n\n" + bank_detail).strip() if detail else bank_detail
    payload: dict[str, Any] = {
        "actions": action_items[:30],
        "action_lines": action_lines[:30],
        "never_archive": bool(meta.get("never_archive")),
        "bank_sync": {
            "level": bank.get("level") if bank else None,
            "summary": bank.get("summary") if bank else None,
            "updated_at": bank.get("updated_at") if bank else None,
            "csv_max_date": bank.get("csv_max_date") if bank else None,
            "ok_n": len(bank.get("ok") or []) if bank else 0,
            "stale": (bank.get("stale") or [])[:20] if bank else [],
            "missing": (bank.get("missing") or [])[:20] if bank else [],
            "unlinkable_n": len(bank.get("unlinkable") or []) if bank else 0,
        },
        "csv_weekly": {
            "last_ok": weekly.get("last_ok") if weekly else None,
            "last_success_at": weekly.get("last_success_at") if weekly else None,
            "last_error": (str(weekly.get("last_error") or "")[:120] or None)
            if weekly
            else None,
            "updated_at": weekly.get("updated_at") if weekly else None,
        }
        if weekly
        else None,
    }
    pending_n = 0
    review_batch: dict[str, Any] = {}
    try:
        rb_path = STATE / "zaim_review_batch.json"
        if rb_path.is_file():
            review_batch = json.loads(rb_path.read_text(encoding="utf-8"))
        cl_path = STATE / "zaim_watch_changelog.json"
        if cl_path.is_file():
            cl = json.loads(cl_path.read_text(encoding="utf-8"))
            entries = list(cl.get("entries") or [])
            ack_id = str(review_batch.get("dashboard_ack_batch_id") or "")
            review_bid = str(review_batch.get("batch_id") or "")
            pending = []
            for e in entries:
                st = e.get("status") or "pending_confirm"
                if st in ("confirmed", "failed", "disputed"):
                    continue
                if st != "pending_confirm":
                    continue
                bid = str(e.get("batch_id") or review_bid or "")
                if ack_id and bid and ack_id == bid:
                    continue
                pending.append(e)
            pending_n = len(pending)
            payload["recent_fixes"] = entries[-40:]
            payload["pending_confirm_count"] = pending_n
            if pending_n and level in ("ok", "info"):
                level = "attention"
    except Exception:
        pass

    # ホーム「Jarvisが直したよ（財務）」— 確認済み batch は出さない。
    # 確認待ちの直しがある間はピンを残す。新規 pending / 新 batch で再表示。
    batch_id = str(review_batch.get("batch_id") or "")
    ack = str(review_batch.get("dashboard_ack_batch_id") or "")
    batch_pending = bool(
        review_batch.get("show_banner") and batch_id and ack != batch_id
    )
    show_banner = bool(batch_pending or pending_n > 0)
    if show_banner and level in ("ok", "info"):
        level = "attention"
    payload["review_batch_id"] = batch_id or None
    payload["dashboard_ack_batch_id"] = ack or None
    payload["show_banner"] = show_banner
    payload["review_lines"] = list(review_batch.get("lines") or [])[:5]
    payload["category_review_count"] = int(
        review_batch.get("category_total")
        or (data.get("category_review_count") or 0)
    )
    # quality JSON の費目候補も載せる（自動適用済みは一覧から外す）
    try:
        raw_cats = list(data.get("category_reviews") or [])[:25]
        payload["category_reviews"] = [
            c for c in raw_cats if not c.get("auto_applied")
        ]
        payload["category_auto_applied_n"] = sum(
            1 for c in raw_cats if c.get("auto_applied")
        )
    except Exception:
        payload["category_reviews"] = []

    learn_last = load_json(STATE / "zaim_learn_last.json") or {}
    learn_rules = load_json(STATE / "zaim_learn_rules.json") or {}
    ready_n = 0
    try:
        ready_n = int(learn_last.get("ready_auto_n") or 0)
        if not ready_n:
            ready_n = sum(
                1
                for v in (learn_rules.get("rules") or {}).values()
                if isinstance(v, dict)
                and not v.get("suppressed")
                and not v.get("conflict")
                and int(v.get("count") or 0) >= 2
            )
    except Exception:
        ready_n = 0
    payload["learn_feedback"] = {
        "learned_n": int(learn_last.get("learned_n") or 0),
        "bootstrap_n": int(learn_last.get("bootstrap_n") or 0),
        "ready_auto_n": ready_n,
        "rule_count": int(
            learn_last.get("rule_count")
            or len(learn_rules.get("rules") or {})
        ),
        "examples": list(learn_last.get("examples") or [])[:5],
        "ready_examples": list(learn_last.get("ready_examples") or [])[:5],
        "updated_at": learn_last.get("updated_at"),
    }

    summary = str(data.get("summary") or "データあり") + weekly_note + bank_note
    if pending_n:
        summary = f"直し確認待ち {pending_n}件 · " + summary
    if show_banner and payload.get("review_lines"):
        summary = (
            "Jarvisが直したよ（財務） · "
            + " / ".join(payload["review_lines"])
            + " · "
            + summary
        )
    elif show_banner and pending_n:
        summary = "Jarvisが直したよ（財務） · " + summary
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload=payload,
    )


def refresh_zaim_quality() -> None:
    """評価前に CSV から再検知（ログイン不要）＋銀行連携鮮度。"""
    import subprocess

    py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    exe = str(py) if py.is_file() else sys.executable
    for script_name in ("jarvis_zaim_quality_check.py", "jarvis_zaim_bank_sync_check.py"):
        script = REPO / "scripts" / script_name
        if not script.is_file():
            continue
        try:
            subprocess.run(
                [exe, str(script)],
                cwd=str(REPO),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except Exception as e:
            print(f"# {script_name} refresh failed: {e}", file=sys.stderr)


def eval_grok_bridge_inbox(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="state なし — scripts/jarvis_bucho_inbox_poll.py を実行",
            cursor_prompt=prompt,
            source=src,
        )
    level = str(data.get("level") or "ok")
    if level not in ("ok", "info", "warn", "attention"):
        level = "ok"
    summary = str(data.get("summary") or "部長ボックス")
    detail = str(data.get("detail") or "")
    pending = data.get("pending") or []
    pending_ui: list[dict[str, Any]] = []
    if isinstance(pending, list):
        for it in pending[:8]:
            if not isinstance(it, dict):
                continue
            pending_ui.append(
                {
                    "name": str(it.get("name") or ""),
                    "mtime": str(it.get("mtime") or ""),
                    "action": str(it.get("action") or ""),
                    "priority": str(it.get("priority") or ""),
                    "title": str(it.get("title") or ""),
                    "body_md": str(it.get("body_md") or "")[:8000],
                }
            )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "pending_count": len(pending) if isinstance(pending, list) else 0,
            "pending": pending_ui,
        },
    )


def eval_hawk_weekly_summary(meta: dict, data: dict | None) -> dict[str, Any]:
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    if not data:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "",
            level="info",
            summary="state なし — jarvis_bucho_inbox_poll.py を実行",
            cursor_prompt=prompt,
            source=src,
        )
    level = str(data.get("level") or "ok")
    if level not in ("ok", "info", "warn", "attention"):
        level = "ok"
    summary = str(data.get("summary") or "ホーク週次サマリー")
    detail = str(data.get("detail") or "")
    items = data.get("items") or []
    items_ui: list[dict[str, Any]] = []
    if isinstance(items, list):
        for it in items[:8]:
            if not isinstance(it, dict):
                continue
            items_ui.append(
                {
                    "name": str(it.get("name") or ""),
                    "mtime": str(it.get("mtime") or ""),
                    "action": str(it.get("action") or ""),
                    "priority": str(it.get("priority") or ""),
                    "title": str(it.get("title") or ""),
                    "body_md": str(it.get("body_md") or "")[:8000],
                }
            )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "",
        level=level,
        summary=summary,
        detail=detail,
        cursor_prompt=prompt,
        source=src,
        payload={
            "item_count": len(items) if isinstance(items, list) else 0,
            "pending": items_ui,
        },
    )


def eval_jarvis_private_backup(meta: dict, data: dict | None) -> dict[str, Any]:
    """`.env.jarvis_private` の age バックアップ鮮度（参照中心・平常は ok）。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    scripts_dir = str(REPO / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        from jarvis_private_backup import evaluate as eval_backup  # type: ignore
    except Exception as e:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "ops",
            level="warn",
            summary=f"評価モジュール読込失敗: {e}",
            cursor_prompt=prompt,
            source=src,
        )
    e = eval_backup(data)
    level = str(e.get("level") or "info")
    if level not in ("ok", "info", "warn", "attention"):
        level = "info"
    detail_lines = [
        f"最終: {e.get('updated_at') or '—'} · {e.get('last_backup_name') or '—'}",
        f"世代: ローカル {e.get('local_generations', '—')} / iCloud {e.get('icloud_generations', '—')}",
        f"正本: {'あり' if e.get('has_source') else 'なし'} · 秘密鍵: {'あり' if e.get('has_private_key') else 'なし'}",
        "復号鍵控え: EasyPass2（手動） · FileVault/TM は OS 別レイヤ",
        "更新: scripts/jarvis_private_backup.py --backup",
    ]
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "ops",
        level=level,
        summary=str(e.get("verdict") or "—"),
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload={
            "days_since_backup": e.get("days_since_backup"),
            "local_generations": e.get("local_generations"),
            "icloud_generations": e.get("icloud_generations"),
            "last_backup_name": e.get("last_backup_name"),
            "show_banner": level in ("warn", "attention"),
        },
    )


def eval_cursor_usage_watch(meta: dict, data: dict | None) -> dict[str, Any]:
    """Cursor Spending の枠％（手動入力）。Other 逼迫で warn / attention。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    scripts_dir = str(REPO / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        from jarvis_cursor_usage_watch import evaluate as eval_usage  # type: ignore
    except Exception as e:
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "ops",
            level="warn",
            summary=f"評価モジュール読込失敗: {e}",
            cursor_prompt=prompt,
            source=src,
        )
    e = eval_usage(data or {})
    level = str(e.get("level") or "info")
    if level not in ("ok", "info", "warn", "attention"):
        level = "info"
    summary = str(e.get("verdict") or "未記録")
    detail_lines = [
        f"プラン: {e.get('plan') or '—'}（Other込み ${e.get('other_included_usd') or '—'}）",
        f"Other Models: {e.get('other_models_pct_used') if e.get('other_models_pct_used') is not None else '—'}%",
        f"Cursor Models: {e.get('cursor_models_pct_used') if e.get('cursor_models_pct_used') is not None else '—'}%",
        f"サイクル末日: {e.get('billing_cycle_end') or '—'}"
        + (
            f"（残{e.get('days_left')}日）"
            if e.get("days_left") is not None
            else ""
        ),
        "Grok Bot: Pro可（週次枠はPro+より小）。Bot多用で枠不足ならPro+再上げ。SuperGrok連携はPro+より高い→採用せず。",
        "更新: scripts/jarvis_cursor_usage_watch.py --set … → --push",
    ]
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "ops",
        level=level,
        summary=summary,
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload={
            "href": "/billing",
            "spending_url": e.get("spending_url")
            or "https://cursor.com/dashboard/spending",
            "show_banner": level in ("warn", "attention"),
            "other_models_pct_used": e.get("other_models_pct_used"),
            "cursor_models_pct_used": e.get("cursor_models_pct_used"),
            "billing_cycle_end": e.get("billing_cycle_end"),
            "days_left": e.get("days_left"),
            "plan": e.get("plan"),
        },
    )


def eval_cursor_pro_plus_downgrade(meta: dict) -> dict[str, Any]:
    """8月一時 Pro Plus → 9月前に Pro へ戻す催促（〜2026-08-24 まで attention）。"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""
    until = date(2026, 8, 24)
    d = today()
    href = "https://www.cursor.com/settings"
    if d <= until:
        days = (until - d).days
        if days == 0:
            summary = "今日が期限 — Pro Plus → Pro の Schedule Downgrade を実行"
            level = "attention"
        elif days <= 3:
            summary = f"残り{days}日（期限 {until.isoformat()}）— 意図しない Pro Plus 継続を防ぐ"
            level = "attention"
        else:
            summary = (
                f"8月は Pro Plus。期限 {until.isoformat()} までに Pro へ戻す"
                f"（あと{days}日）"
            )
            level = "attention"
        return card(
            item_id=meta["id"],
            title=title,
            category=meta.get("category") or "ops",
            level=level,
            summary=summary,
            detail=(
                "Cursor Settings → Billing / Plan で Schedule Downgrade。"
                "ホーム最上段にも同内容を固定表示（期限後は自動で消える）。"
            ),
            cursor_prompt=prompt,
            source=src,
            payload={
                "show_until": until.isoformat(),
                "href": href,
                "pin_home_top": True,
                "show_banner": True,
            },
        )
    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "ops",
        level="ok",
        summary=f"期限（{until.isoformat()}）経過 — 表示オフ（完了扱い）",
        detail="ダウングレード済みか要確認。未実施なら /billing と Cursor Settings を確認。",
        cursor_prompt=prompt,
        source=src,
        payload={
            "show_until": until.isoformat(),
            "href": href,
            "pin_home_top": False,
            "show_banner": False,
        },
    )


def eval_cursor_worker_queue(meta: dict, data: dict | None) -> dict[str, Any]:
    """cards / watch_status / triage_items の Mac Cursor キュー・ワーカー状況を可視化"""
    title = meta["title"]
    prompt = meta.get("cursor_prompt") or ""
    src = meta.get("source") or ""

    st = data or {}
    counts = st.get("counts") or {}
    q_count = counts.get("queued", 0)
    r_count = counts.get("running", 0)
    e_count = counts.get("error", 0)
    d_count = counts.get("done_recent", 0)

    queued_items = st.get("queued_items") or []
    running_items = st.get("running_items") or []
    error_items = st.get("error_items") or []
    recent_done = st.get("recent_done") or []

    # レベル判定
    if e_count > 0:
        level = "warn"
    elif r_count > 0 or q_count > 0:
        level = "attention"
    else:
        level = "ok"

    summary_parts = []
    if r_count > 0:
        first_r = running_items[0]["title"] if running_items else ""
        summary_parts.append(f"処理中 {r_count}件（{first_r}）")
    if q_count > 0:
        first_q = queued_items[0]["title"] if queued_items else ""
        summary_parts.append(f"待機 {q_count}件（{first_q}）")
    if e_count > 0:
        first_e = error_items[0]["title"] if error_items else ""
        summary_parts.append(f"エラー {e_count}件（{first_e}）")

    if not summary_parts:
        if d_count > 0:
            first_d = recent_done[0]
            summary_parts.append(f"正常待機中（直近完了: {first_d.get('title')}）")
        else:
            summary_parts.append("待機キューなし（正常稼働中）")

    detail_lines = [
        f"待機キュー: {q_count}件 / 処理中: {r_count}件 / 失敗: {e_count}件 / 直近完了: {d_count}件",
        f"ワーカー最終更新: {st.get('last_heartbeat') or '—'}",
        "Mac launchd: com.matsunoma.jarvis.cursor-revise-worker (45秒間隔)",
        "即時実行 / リトライ: scripts/jarvis_card_cursor_ask_worker.py",
    ]
    if queued_items:
        detail_lines.append("【待機中の相談】")
        for it in queued_items[:3]:
            req = str(it.get("requested_at") or "—")[:16]
            detail_lines.append(f"・[{it.get('kind')}] {it.get('title')} (依頼: {req})")
    if error_items:
        detail_lines.append("【エラー発生中の相談】")
        for it in error_items[:3]:
            detail_lines.append(f"・[{it.get('kind')}] {it.get('title')}: {str(it.get('error') or '不明')[:60]}")

    return card(
        item_id=meta["id"],
        title=title,
        category=meta.get("category") or "ops",
        level=level,
        summary=" · ".join(summary_parts),
        detail="\n".join(detail_lines),
        cursor_prompt=prompt,
        source=src,
        payload={
            "counts": counts,
            "queued_items": queued_items,
            "running_items": running_items,
            "error_items": error_items,
            "recent_done": recent_done,
            "last_heartbeat": st.get("last_heartbeat"),
            "href": "/situation#watch-cursor_worker_queue",
            "show_banner": level in ("warn", "attention"),
        },
    )


EVALUATORS = {
    "etc_mileage": lambda m: eval_etc(m, load_json(STATE / "etc_monthly.json")),
    "vpoint": lambda m: eval_vpoint(m),
    "rent_step": lambda m: eval_rent_step(m),
    "card_annual_fee": lambda m: eval_card_annual_fee(
        m, load_json(STATE / "card_annual_fee.json")
    ),
    "card_debit_watch": lambda m: eval_card_debit_watch(
        m, load_json(STATE / "card_debit_watch.json")
    ),
    "airwallet_banks": lambda m: eval_airwallet_banks(
        m, load_json(STATE / "airwallet_banks_weekly.json")
    ),
    "line_export": lambda m: eval_line_export(m, load_json(STATE / "line_export_reminder.json")),
    "energy_cf": lambda m: eval_energy_cf(m, load_json(STATE / "energy_cf.json")),
    "westudy_weekly": lambda m: eval_westudy(m, load_json(STATE / "westudy_weekly_watch.json")),
    "glucon_report_due": lambda m: eval_glucon_report(
        m, load_json(STATE / "glucon_report.json")
    ),
    "quiet_edge_due": lambda m: (
        __import__("subprocess").run(
            [
                sys.executable,
                str(REPO / "scripts" / "jarvis_quiet_edge_due_check.py"),
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=60,
        ),
        eval_quiet_edge_due(m, load_json(STATE / "quiet_edge_due.json")),
    )[1],
    "mobile_plan": lambda m: eval_mobile_plan(
        m, load_json(STATE / "mobile_plan.json")
    ),
    "openchat_threads": lambda m: eval_openchat(m),
    "square_probe": lambda m: eval_square(m, load_json(STATE / "square_probe.json")),
    "chrline_version": lambda m: eval_chrline(m, load_json(STATE / "chrline_version.json")),
    "car_loan": lambda m: eval_car_loan(m, load_json(STATE / "car_loan.json")),
    "sbi_vpoint_up": lambda m: eval_sbi(m, load_json(STATE / "sbi_vpoint_up_checklist.json")),
    "night_triage": lambda m: eval_night_triage(m, load_json(STATE / "night_triage" / "queue.json")),
    "zaim_quality": lambda m: (
        refresh_zaim_quality(),
        eval_zaim_quality(m, load_json(STATE / "zaim_quality_watch.json")),
    )[1],
    "cursor_pro_plus_downgrade": lambda m: eval_cursor_pro_plus_downgrade(m),
    "cursor_usage_watch": lambda m: eval_cursor_usage_watch(
        m, load_json(STATE / "cursor_usage_watch.json")
    ),
    "cursor_worker_queue": lambda m: eval_cursor_worker_queue(
        m, load_json(STATE / "cursor_worker_status.json")
    ),
    "jarvis_private_backup": lambda m: eval_jarvis_private_backup(
        m, load_json(STATE / "jarvis_private_backup.json")
    ),
    "grok_bridge_inbox": lambda m: eval_grok_bridge_inbox(
        m, load_json(STATE / "grok_bridge_inbox.json")
    ),
    "hawk_weekly_summary": lambda m: eval_hawk_weekly_summary(
        m, load_json(STATE / "hawk_weekly_summary.json")
    ),
    "kanji_ops": lambda m: eval_kanji_ops(m, load_json(STATE / "kanji_ops.json")),
    "grandole_201_aircon": lambda m: eval_grandole_201_aircon(
        m, load_json(STATE / "grandole_201_aircon.json")
    ),
}


def collect() -> dict[str, Any]:
    reg = load_registry()
    archive = load_archive()
    archived_map = archive.get("archived") or {}
    popup_levels = set(reg.get("popup_levels") or ["attention", "warn"])
    items_out: list[dict[str, Any]] = []
    for meta in reg.get("items") or []:
        if not meta.get("enabled", True):
            continue
        iid = meta.get("id") or ""
        fn = EVALUATORS.get(iid)
        if not fn:
            # gha:ops_fail_watch のアイテム（gha_workflow_fail 等）は jarvis_ops_fail_watch.py が直接管理するためスキップ
            if str(meta.get("source") or "").startswith("gha:ops_fail_watch"):
                continue
            items_out.append(
                card(
                    item_id=iid,
                    title=meta.get("title") or iid,
                    category=meta.get("category") or "",
                    level="info",
                    summary="評価器未実装",
                    cursor_prompt=meta.get("cursor_prompt") or "",
                    source=meta.get("source") or "",
                )
            )
            continue
        try:
            c = fn(meta)
        except Exception as e:
            c = card(
                item_id=iid,
                title=meta.get("title") or iid,
                category=meta.get("category") or "",
                level="warn",
                summary=f"評価エラー: {e}",
                cursor_prompt=meta.get("cursor_prompt") or "",
                source=meta.get("source") or "",
            )
        if meta.get("never_archive"):
            c["status"] = "active"
            c.pop("archived_at", None)
            pl = c.get("payload") if isinstance(c.get("payload"), dict) else {}
            pl = dict(pl)
            pl["never_archive"] = True
            c["payload"] = pl
            if iid in archived_map:
                del archived_map[iid]
                archive["archived"] = archived_map
                save_archive(archive)
        else:
            arch = archived_map.get(iid)
            if arch:
                c["status"] = "archived"
                c["archived_at"] = arch.get("archived_at")
            else:
                c["status"] = "active"
        items_out.append(c)

    active = [i for i in items_out if i.get("status") == "active"]
    popup = [i for i in active if i.get("level") in popup_levels]
    return {
        "updated_at": now_iso(),
        "registry": str(YAML_PATH.relative_to(REPO)),
        "counts": {
            "total": len(items_out),
            "active": len(active),
            "archived": len(items_out) - len(active),
            "popup": len(popup),
            "attention": sum(1 for i in active if i.get("level") == "attention"),
            "warn": sum(1 for i in active if i.get("level") == "warn"),
            "ok": sum(1 for i in active if i.get("level") == "ok"),
        },
        "popup_item_ids": [i["id"] for i in popup],
        "items": items_out,
    }


def registry_meta_by_id(item_id: str) -> dict[str, Any] | None:
    for meta in (load_registry().get("items") or []):
        if meta.get("id") == item_id:
            return meta
    return None


def archive_item(item_id: str) -> bool:
    meta = registry_meta_by_id(item_id)
    if meta and meta.get("never_archive"):
        print(f"# refuse archive (never_archive): {item_id}", file=sys.stderr)
        return False
    data = load_archive()
    data.setdefault("archived", {})[item_id] = {"archived_at": now_iso()}
    save_archive(data)
    return True


def unarchive_item(item_id: str) -> bool:
    data = load_archive()
    arch = data.get("archived") or {}
    if item_id not in arch:
        return False
    del arch[item_id]
    data["archived"] = arch
    save_archive(data)
    return True


def write_result(result: dict[str, Any]) -> Path:
    STATE.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return OUT_PATH


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Jarvis situation watch aggregator")
    ap.add_argument("--json", action="store_true", help="stdout に JSON")
    ap.add_argument("--write", action="store_true", default=True, help="JSON 書き出し（既定）")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--archive", metavar="ID", help="項目をアーカイブ")
    ap.add_argument("--unarchive", metavar="ID", help="アーカイブ解除")
    args = ap.parse_args(argv)

    if args.archive:
        archive_item(args.archive)
        print(f"# archived {args.archive}")
    if args.unarchive:
        unarchive_item(args.unarchive)
        print(f"# unarchived {args.unarchive}")

    result = collect()
    if not args.no_write:
        path = write_result(result)
        print(f"# wrote {path}", file=sys.stderr)
    c = result["counts"]
    print(
        f"# situation watch: active={c['active']} popup={c['popup']} "
        f"attention={c['attention']} warn={c['warn']} ok={c['ok']}",
        file=sys.stderr,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for it in result["items"]:
            if it.get("status") == "archived":
                continue
            print(f"  [{it['level']:9}] {it['title']}: {it['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""KURASHIFT Tier3 — 高スコア候補を 114（物件一次判定）の振分へ渡す。ここでは送信しない。

2026-12-05〜（松野さん依頼）: 問合せ送信は 114 経由・511 の送信キュー1本にそろえた。
  - Tier3 候補（即死KW除外・1社1日1通・最高スコア優先）を 114 の classify_lane で A/B/C に振る
  - A（自動送信の条件がそろう）→ 511 の送信キュー（enqueue_inquiry_job, auto=True）。
    1日の上限・全停止・source=orca の拒否は 511 側でまとめて判定
  - B → #consult の Yes/No（カード投稿は Mac の 114 定期が出す。ここからは投稿しない）
  - C → 報告のみ
  - 全停止: config/kurashift_re_inquiry_auto.yaml の inquiry_send_stop / env JARVIS_INQUIRY_SEND_STOP

既定は dry-run（振分の確認のみ）。511 キューに積むのは:
  --i-confirm-send（互換の名前。意味は「511 へ渡す」）かつ YAML tier3_auto_send.enabled: true

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_tier3_auto_send.py
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_tier3_auto_send.py --i-confirm-send --dry-run-send
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_kurashift_re_inquiry_rules import (  # noqa: E402
    evaluate_inquiry_candidate,
    filter_tier3_by_company_rate_limit,
    find_instant_death_keyword,
    inquiry_send_stop_reason,
    load_config,
    score_of,
)

SOURCE_TIER3_A = "tier3_via_114_a"


def sb_client() -> Any:
    from jarvis_kurashift_re_inquiry import sb_client as _sb

    return _sb()


def list_tier3_candidates(
    sb: Any, cfg: dict[str, Any]
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    r = (
        sb.table("kurashift_re_deals")
        .select("*")
        .in_("status", ["info", "viewing", "passed"])
        .limit(300)
        .execute()
    )
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for deal in r.data or []:
        # 即死キーワードを二重防御
        if find_instant_death_keyword(deal, cfg):
            continue
        ev = evaluate_inquiry_candidate(deal, cfg)
        if ev.get("tier3_eligible") or ev.get("tier3"):
            out.append((deal, ev))
    return out


def send_line_notification(text: str) -> bool:
    """松野様専用LINEへプッシュ通知（設定されている場合）。"""
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    to_id = (
        os.environ.get("LINE_TO_USER_ID", "").strip()
        or os.environ.get("LINE_TO_GROUP_ID", "").strip()
    )
    if not token or not to_id:
        return False
    payload = json.dumps(
        {"to": to_id, "messages": [{"type": "text", "text": text[:5000]}]},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.line.me/v2/bot/message/push",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.getcode() < 300
    except Exception as e:
        print(f"  [LINE通知送信エラー]: {e}")
        return False


def write_jarvis_box_report(title: str, body: str) -> bool:
    """Jarvis Box (admin Drive 【with Grok bot】/outbox_to_teams/re/) へ朝刊MDを配置。"""
    try:
        from jarvis_bucho_bridge_lib import outbox_dir_for_target

        outbox = outbox_dir_for_target("re")
        if outbox and outbox.is_dir():
            today_str = date.today().isoformat()
            filename = f"{today_str}_朝刊_第一問合せ実績.md"
            target_file = outbox / filename
            content = (
                f"# Jarvis → Grok (不動産チーム)\n"
                f"target: re\n"
                f"priority: normal\n"
                f"action: memo\n"
                f"title: {title}\n"
                f"---\n"
                f"{body}\n"
            )
            target_file.write_text(content, encoding="utf-8")
            print(f"  [Jarvis Box書込完了]: {target_file}")
            return True
    except Exception as e:
        # GitHub Actions環境などDriveマウントが無い場合はスキップしてログ出力
        print(f"  [Jarvis Box書込スキップ (ローカルDrive非マウント等)]: {e}")
    return False


def build_morning_report(
    *,
    today_str: str,
    queued_items: list[dict[str, Any]],
    lane_counts: dict[str, int],
    held: list[dict[str, Any]],
    skipped_by_company: list[dict[str, Any]],
    is_dry_run: bool,
) -> str:
    status_header = "【試行・確認】" if is_dry_run else "【完了】"
    lines = [
        f"☀️ 【KURASHIFT】Tier3 候補→114振分レポート {status_header}",
        f"日付: {today_str}",
        f"振分: A={lane_counts.get('A', 0)} / B={lane_counts.get('B', 0)} / C={lane_counts.get('C', 0)}",
        f"511 送信キューへ: {len(queued_items)}件（送信は 511 の Mac worker。上限は 511 側で全経路まとめて数える）",
        "",
        "■ 511 へ渡した案件:",
    ]
    if queued_items:
        for idx, item in enumerate(queued_items, 1):
            lines.append(f"{idx}. [{item.get('score')}点] {str(item.get('title'))[:35]}…")
    else:
        lines.append("（なし）")
    if held:
        lines.append("")
        lines.append(f"■ 511 で止めた（上限・全停止・重複など）: {len(held)}件")
        for h in held[:5]:
            lines.append(f"  · {h.get('skipped')}: {str(h.get('title'))[:30]}…")
    if skipped_by_company:
        lines.append("")
        lines.append(f"■ 1社1通制限で保留: {len(skipped_by_company)}件")
    lines.extend([
        "",
        "■ B（要判断）は Mac の 114 定期が #consult に Yes/No カードを出します。",
    ])
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Tier3 候補を 114 振分→511 キューへ（ここでは送信しない）")
    ap.add_argument(
        "--i-confirm-send",
        action="store_true",
        help="YAML enabled のときだけ A を 511 キューへ積む（名前は互換）",
    )
    ap.add_argument("--limit", type=int, default=0, help="今回 511 へ渡す上限（0=制限なし。1日上限は 511 側）")
    ap.add_argument(
        "--dry-run-send",
        action="store_true",
        help="511 キューにも積まず、振分と判定だけ見る",
    )
    args = ap.parse_args()

    cfg = load_config()
    t3_cfg = cfg.get("tier3_auto_send") or {}
    enabled = bool(t3_cfg.get("enabled"))

    stop = inquiry_send_stop_reason(cfg)
    print("📎 KURASHIFT Tier3 → 114 振分（送信は 511 の1本）")
    print(f"- YAML tier3_auto_send.enabled: {enabled}")
    print(f"- 全停止: {stop or 'なし'}")
    if stop:
        print("🛑 全停止中のため、Tier3 からは何も渡しません。")
        print(
            "KURASHIFT_RESULT:"
            + json.dumps(
                {"enabled": enabled, "queued": 0, "skipped_reason": "send_stopped", "stop": stop},
                ensure_ascii=False,
            )
        )
        return 0

    from jarvis_property_gate_114 import hand_a_to_511
    from jarvis_property_gate_lib import classify_lane

    sb = sb_client()
    raw_candidates = list_tier3_candidates(sb, cfg)
    accepted_candidates, skipped_by_company = filter_tier3_by_company_rate_limit(
        raw_candidates, cfg
    )
    print(
        f"- 候補全件: {len(raw_candidates)}件 → 1社1通フィルタ後: {len(accepted_candidates)}件"
        f" (同社保留: {len(skipped_by_company)}件)"
    )

    apply = bool(args.i_confirm_send) and enabled
    dry = not apply or bool(args.dry_run_send)
    if args.i_confirm_send and not enabled:
        print("ℹ️ tier3_auto_send.enabled が false のため、511 へは渡さず振分だけ表示します。")

    lane_counts = {"A": 0, "B": 0, "C": 0}
    queued_items: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    errors = 0
    for deal, ev in accepted_candidates:
        lane = classify_lane(deal)
        ln = lane.get("lane") or "C"
        lane_counts[ln] = lane_counts.get(ln, 0) + 1
        title = str(deal.get("title") or deal.get("id"))
        score = score_of(deal)
        line = f"  · lane={ln} [スコア={score:.1f}] {title[:40]} — {lane.get('reason')}"
        if ln != "A" or not lane.get("auto_send"):
            print(line)
            continue
        if args.limit > 0 and len(queued_items) >= args.limit:
            held.append({"title": title, "skipped": "run_limit"})
            print(line + " → 今回の上限で保留")
            continue
        r = hand_a_to_511(sb, deal, lane, source=SOURCE_TIER3_A, dry_run=dry) or {}
        if not r.get("ok"):
            errors += 1
            print(line + f" → 511 失敗: {r.get('error')}")
        elif r.get("skipped"):
            held.append({"title": title, "skipped": r.get("skipped")})
            print(line + f" → 511 で止めた: {r.get('skipped')}")
        else:
            queued_items.append({"id": str(deal.get("id")), "title": title, "score": score})
            print(line + (" → 511 へ（dry-run）" if dry else f" → 511 キュー job={r.get('job_id')}"))

    today_str = date.today().isoformat()
    report_text = build_morning_report(
        today_str=today_str,
        queued_items=queued_items,
        lane_counts=lane_counts,
        held=held,
        skipped_by_company=skipped_by_company,
        is_dry_run=dry,
    )
    print("\n" + "=" * 50)
    print(report_text)
    print("=" * 50 + "\n")

    line_ok = False
    box_ok = False
    if not dry and queued_items:
        line_ok = send_line_notification(report_text)
        box_ok = write_jarvis_box_report(
            title=f"Tier3振分_{today_str}",
            body=report_text,
        )

    print(
        "KURASHIFT_RESULT:"
        + json.dumps(
            {
                "enabled": enabled,
                "dry_run": dry,
                "candidates": len(accepted_candidates),
                "lanes": lane_counts,
                "queued": len(queued_items),
                "held": len(held),
                "skipped_by_company": len(skipped_by_company),
                "errors": errors,
                "direct_send": 0,
                "line_notified": line_ok,
                "box_written": box_ok,
            },
            ensure_ascii=False,
        )
    )
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

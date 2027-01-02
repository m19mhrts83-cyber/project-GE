#!/usr/bin/env python3
"""114 物件一次判定係 — Grok調査後の進行ゲート（A/B/C）＋ Slack。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --scan
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --scan --post
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --deal-id UUID --post
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --heal-handoff

正本: docs/AIエージェントチーム/23_物件進行ゲート_Grok調査_20261012.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_property_gate_lib import (  # noqa: E402
    JST,
    already_gated,
    classify_lane,
    fetch_gate_candidates,
    format_a_line,
    b_card_blocks,
    format_b_card,
    prefer_url_buttons,
    format_c_digest,
    heal_handoff_status,
    load_state,
    mark_deal_state,
    now_iso,
    now_jst_date,
    post_slack,
    save_state,
    sb_client,
)

LOG_DIR = (
    REPO
    / "docs"
    / "AIエージェントチーム"
    / "100_連絡・物件動向把握室"
    / "114_物件一次判定係"
    / "logs"
)


def _write_log(rows: list[dict]) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(JST).strftime("%Y%m%d_%H%M%S")
    path = LOG_DIR / f"{stamp}_gate114.md"
    lines = [f"# 114 進行ゲート {stamp}", ""]
    for r in rows:
        lines.append(
            f"- lane={r.get('lane')} deal=`{r.get('deal_id')}` "
            f"{r.get('title', '')[:40]} — {r.get('reason')}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def post_c_digest(st: dict, text: str, *, dry_run: bool) -> dict:
    """Cレーンのサマリの出し先。新ルールでは #ai-hub の1スレッド（その日の親1通＋返信、または固定スレッド）。

    設定・戻しは scripts/jarvis_report_quiet_100.py（P114_C_TO_HUB／P114_C_HUB_THREAD_TS・差し替え）。
    #ai-hub に出せない時（Bot トークン無し等）は #report に落とさず、出さない（ログには残る）。
    """
    import jarvis_report_quiet_100 as quiet

    if not quiet.c_digest_to_hub():
        return post_slack("report", text, dry_run=dry_run)
    day = now_jst_date()
    saved = st.get("digest_c_hub") if isinstance(st.get("digest_c_hub"), dict) else {}
    parent = quiet.P114_C_HUB_THREAD_TS or (saved.get("parent_ts") if saved.get("date") == day else "") or ""
    pr = quiet.post_hub_thread(
        text,
        agent="114",
        agent_label="114 物件一次判定 Cレーン",
        day=day,
        parent_ts=parent,
        dry_run=dry_run,
    )
    if pr.get("parent_ts") and not dry_run and not quiet.P114_C_HUB_THREAD_TS:
        st["digest_c_hub"] = {"date": day, "parent_ts": pr["parent_ts"]}
    pr["via"] = "ai-hub-thread"
    return pr


def hand_a_to_511(
    sb, deal: dict, lane: dict, *, source: str, dry_run: bool, post_report: bool = True
) -> dict | None:
    """A レーンでふるい合格（auto_send）の時だけ 511 の送信キューへ。

    試し期間・上限・全停止・orca は 511 側（enqueue_inquiry_job）で判定。
    実際に積めた時だけ #report に1行（既存の報告経路 post_slack）。
    """
    if lane.get("lane") != "A" or not lane.get("auto_send"):
        return None
    from jarvis_property_gate_lib import enqueue_inquiry_job

    r = enqueue_inquiry_job(sb, deal, source=source, dry_run=dry_run, auto=True)
    if post_report and not dry_run and r.get("ok") and r.get("job_id") and not r.get("skipped"):
        import jarvis_report_quiet_100 as quiet

        if not quiet.should_post_114_queued():
            # 済みの報告は #report に出さない。結果は 114 の実行ログ（r の enqueue 欄）に残る
            r["report"] = {"ok": True, "skipped": "quiet_normal_logged_only"}
            return r
    if post_report and not dry_run and r.get("ok") and r.get("job_id") and not r.get("skipped"):
        from jarvis_inquiry_sieve import format_report_line, trial_status

        line = format_report_line(deal, trial_status().get("trial_id") or "", r.get("job_id"))
        r["report"] = post_slack("report", line, dry_run=False)
    return r


def _days_ago(n: int) -> str:
    from datetime import timedelta, timezone

    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()[:10]


def _save_precheck(sb, deal: dict, pre: dict) -> None:
    """調べの結果を summary_json.gate_precheck に残す（判断ページ用。他のキーと列は触らない）。"""
    import jarvis_property_gate_precheck as precheck

    try:
        cur = (
            sb.table("kurashift_re_deals").select("summary_json").eq("id", str(deal["id"])).limit(1).execute()
        )
        sj = ((cur.data or [{}])[0].get("summary_json")) or {}
        if not isinstance(sj, dict):
            return
        sj = {**sj, "gate_precheck": precheck.compact(pre)}
        sb.table("kurashift_re_deals").update({"summary_json": sj}).eq("id", str(deal["id"])).execute()
    except Exception as e:
        print(f"⚠️ precheck の保存に失敗 {deal.get('id')}: {type(e).__name__}", file=sys.stderr)


def process_deal(
    sb,
    deal: dict,
    *,
    st: dict,
    post: bool,
    dry_run: bool,
    force: bool,
    run_a511: bool,
    post_b: bool = True,
    precheck_preview: bool = False,
) -> dict:
    healed = heal_handoff_status(sb, deal)
    if healed:
        deal = healed
    lane = classify_lane(deal)
    deal_id = str(deal["id"])
    title = str(deal.get("title") or "")
    pcfg: dict = {}
    if lane["lane"] == "B":
        # P1 種別（通信なし）: 物件ではないメール（自分の問合せの受付控え等）は B に上げず C（報告のみ）
        import jarvis_property_gate_precheck as precheck

        pcfg = precheck.load_config()
        kind = precheck.mail_kind(deal) if pcfg["enabled"] else precheck.KIND_LISTING
        if kind != precheck.KIND_LISTING and pcfg["non_listing_to_c"]:
            lane = {
                **lane,
                "lane": "C",
                "reason": precheck.c_reason(kind),
                "reason_code": f"not_listing_{kind}",
                "was_b_reason": lane.get("reason"),
            }
    out = {
        "deal_id": deal_id,
        "title": title,
        "lane": lane["lane"],
        "reason": lane.get("reason"),
        "listen": lane.get("listen"),
        "inquiry_action": lane.get("inquiry_action"),
        "inquiry_status": lane.get("inquiry_status"),
    }
    if lane.get("reason_code"):
        out["reason_code"] = lane["reason_code"]
    if already_gated(st, deal_id, lane["lane"], deal=deal) and not force:
        out["skipped"] = "already_gated"
        return out

    if lane["lane"] == "B":
        # P2〜P10 最低限の調べ（カードを出す前。失敗してもカードは出す）
        pre = None
        held = ((st.get("deals") or {}).get(deal_id) or {}).get("precheck_held_at") or ""
        if held and not force and held[:10] >= _days_ago(7):
            out["skipped"] = "precheck_held"  # 材料不足で B に上げなかった物は7日は調べ直さない
            return out
        # 投稿する時と1件指定の下見の時だけ調べる（一覧の下見で全件に通信しない）
        if pcfg.get("enabled") and post_b and (post or precheck_preview):
            try:
                pre = precheck.run_precheck(deal, sb, cfg=pcfg)
            except Exception as e:  # 調べが落ちても振分・投稿は止めない
                print(f"⚠️ precheck 失敗 {deal_id}: {type(e).__name__}: {e}", file=sys.stderr)
        # 同じ会社・同じ物件の受付控えがある＝Web フォームから問合せ済み。B のカードに出さない（2026-12-27）
        if post or precheck_preview:
            from jarvis_property_gate_lib import RECEIPT_CODE, ledger_receipt_reason

            loc = (((pre or {}).get("facts") or {}).get("location") or {}).get("value")
            rr = ledger_receipt_reason(
                sb, deal, location=str(loc or ""), price_man=(pre or {}).get("price_man")
            )
            if rr:
                lane = {**lane, "lane": "C", "reason": rr, "reason_code": RECEIPT_CODE,
                        "was_b_reason": lane.get("reason")}
                out.update(lane="C", reason=rr, reason_code=RECEIPT_CODE)
                out["_c_pair"] = (deal, lane)
                return out
        if pre is not None:
            out["precheck"] = {
                "sufficient": bool(pre.get("sufficient")),
                "missing": pre.get("missing") or [],
            }
            # 前に見送り済み（問合せ済み）の同じ物件がまた来た時は C に回さず B のまま出す（12/16 の決定）
            if not pre.get("sufficient") and pcfg.get("hold_when_insufficient") and not pre.get("prior_flag"):
                # 設定で「材料不足は B に上げない」を選んだ時だけ（既定は上げる）。下書きは残す
                if post and not dry_run:
                    precheck.save_ask_draft(deal_id, pre.get("ask_draft") or "")
                    _save_precheck(sb, deal, pre)
                    mark_deal_state(st, deal_id, deal=deal, lane="C", precheck_held_at=now_iso(),
                                    reason="材料不足")
                lane = {
                    **lane,
                    "lane": "C",
                    "reason": "材料不足（" + "・".join(pre.get("missing") or []) + "）",
                    "reason_code": "precheck_insufficient",
                }
                out["lane"], out["reason"] = "C", lane["reason"]
                out["_c_pair"] = (deal, lane)
                return out
        url_mode = prefer_url_buttons()
        text = format_b_card(deal, lane, include_action_links=url_mode, pre=pre)
        blocks = b_card_blocks(deal, lane, url_mode=url_mode, pre=pre)
        if pre is not None and post and post_b and not dry_run:
            path = precheck.save_ask_draft(deal_id, pre.get("ask_draft") or "")
            if path:
                out["ask_draft"] = path
            _save_precheck(sb, deal, pre)
        if post and post_b and url_mode and not dry_run:
            if not (os.environ.get("SLACK_BOT_TOKEN") or "").strip() or not (
                os.environ.get("SLACK_SIGNING_SECRET") or ""
            ).strip():
                print(
                    "ℹ️ SLACK_BOT_TOKEN / SLACK_SIGNING_SECRET なし"
                    " → URL ボタンで投稿（ブラウザで Yes/No）",
                    file=sys.stderr,
                )
        if post and post_b:
            pr = post_slack(
                "consult",
                text,
                dry_run=dry_run,
                username="114 物件一次判定",
                blocks=blocks,
            )
            out["slack"] = pr
            if pr.get("ok") and not dry_run:
                mark_deal_state(
                    st,
                    deal_id,
                    deal=deal,
                    lane="B",
                    b_card_posted_at=now_iso(),
                    reason=lane.get("reason"),
                )
                # 並列実行の再掲防止: 1件ごとに state を即保存
                from jarvis_property_gate_lib import save_state

                save_state(st)
        elif post and not post_b:
            # 上限で今回出せない分は「保留」として記録（リマインドが拾う）
            out["deferred"] = True
            if not dry_run:
                mark_deal_state(
                    st,
                    deal_id,
                    deal=deal,
                    lane="B",
                    b_deferred_at=now_iso(),
                    reason=lane.get("reason"),
                )
                from jarvis_property_gate_lib import save_state

                save_state(st)
        else:
            out["preview"] = text
        return out

    if lane["lane"] == "A" and lane.get("auto_send"):
        # ふるい合格 → 511 の送信キューへ（#report の1行は積めた時だけ hand_a_to_511 が出す）
        jr = hand_a_to_511(
            sb,
            deal,
            lane,
            source="gate_114_auto_a",
            dry_run=dry_run or not (post or run_a511),
        )
        out["enqueue"] = jr
        queued = bool(jr and jr.get("ok") and not jr.get("skipped") and not jr.get("dry_run"))
        if not queued:
            # 上限・試し期間外などで積めなかった物は印を付けず、次回また振る
            out["held"] = (jr or {}).get("skipped") or (jr or {}).get("error") or (
                "dry_run" if (jr or {}).get("dry_run") else "not_queued"
            )
        elif not dry_run:
            mark_deal_state(
                st,
                deal_id,
                deal=deal,
                lane="A",
                a_done_at=now_iso(),
                reason=lane.get("reason"),
                trial_id=(lane.get("trial") or {}).get("trial_id"),
            )
            from jarvis_property_gate_lib import save_state

            save_state(st)
        return out

    if lane["lane"] == "A":
        text = format_a_line(deal, lane)
        if post:
            pr = post_slack("report", text, dry_run=dry_run)
            out["slack"] = pr
        else:
            out["preview"] = text
        if run_a511:
            jr = hand_a_to_511(sb, deal, lane, source="gate_114_auto_a", dry_run=dry_run)
            if jr is not None:
                out["enqueue"] = jr
        if post and not dry_run:
            mark_deal_state(
                st,
                deal_id,
                deal=deal,
                lane="A",
                a_done_at=now_iso(),
                reason=lane.get("reason"),
            )
            from jarvis_property_gate_lib import save_state

            save_state(st)
        return out

    # C — digest later
    out["_c_pair"] = (deal, lane)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scan", action="store_true", help="候補 deals を走査")
    ap.add_argument("--deal-id", default="", help="1件指定")
    ap.add_argument("--post", action="store_true", help="Slack 投稿")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="既投稿でも再掲")
    ap.add_argument(
        "--auto-a-send",
        action="store_true",
        help="（互換）--post なしでも、ふるい合格の A を 511 の送信キューへ積む。--post 時は常に積む",
    )
    ap.add_argument(
        "--heal-handoff",
        action="store_true",
        help="awaiting_grok 誤ラベルを awaiting_first_inquiry へ一括修復",
    )
    ap.add_argument(
        "--trial-summary",
        nargs="?",
        const="",
        default=None,
        metavar="TRIAL_ID",
        help="ふるい試しの見直し材料（自動送信の件数・返事・送らなければよかった）を数える（読むだけ）。"
        "印を付けると前の試しも引ける（例: --trial-summary sieve-trial-1）。省くと設定の今の印",
    )
    ap.add_argument(
        "--sieve-stats",
        action="store_true",
        help="候補をふるい線に当て、振分と条件ごとの 合う・外れ・不明 の件数だけ出す（読むだけ。書き込み・投稿なし）",
    )
    ap.add_argument(
        "--trial-regret",
        default="",
        metavar="DEAL_ID",
        help="試しの自動送信分に「送らなければよかった」の印を付ける（--reason 必須。--dry-run で書かずに確認）",
    )
    ap.add_argument(
        "--trial-regret-undo",
        default="",
        metavar="DEAL_ID",
        help="「送らなければよかった」の印を外す",
    )
    ap.add_argument("--reason", default="", help="--trial-regret の理由（本人の言葉そのまま）")
    ap.add_argument("--by", default="", help="印を付けた人（例: 100こんぶ隊長）")
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument(
        "--max-b",
        type=int,
        default=5,
        help="1回で出す Bカードの上限（超過分は保留として記録し翌回へ）",
    )
    ap.add_argument(
        "--c-list",
        action="store_true",
        help="C を件数サマリではなくタイトル羅列（旧挙動。通常は使わない）",
    )
    args = ap.parse_args()

    if os_disabled():
        print("property_gate disabled")
        return 0

    sb = sb_client()
    st = load_state()

    if args.trial_regret or args.trial_regret_undo:
        from jarvis_property_gate_lib import mark_trial_regret

        r = mark_trial_regret(
            sb,
            args.trial_regret or args.trial_regret_undo,
            reason=args.reason,
            by=args.by,
            undo=bool(args.trial_regret_undo),
            dry_run=args.dry_run,
        )
        print("KURASHIFT_RESULT:" + json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1

    if args.trial_summary is not None:
        from jarvis_inquiry_sieve import trial_status
        from jarvis_property_gate_lib import trial_summary

        tr = trial_status()
        tid = str(args.trial_summary).strip() or tr.get("trial_id") or ""
        print("KURASHIFT_RESULT:" + json.dumps(
            {"trial": tr, **trial_summary(sb, tid)}, ensure_ascii=False
        ))
        return 0

    if args.sieve_stats:
        from jarvis_property_gate_lib import sieve_stats

        print("KURASHIFT_RESULT:" + json.dumps(
            sieve_stats(fetch_gate_candidates(sb, limit=args.limit)), ensure_ascii=False
        ))
        return 0

    if args.heal_handoff:
        n = 0
        for deal in fetch_gate_candidates(sb, limit=args.limit):
            h = heal_handoff_status(sb, deal)
            if h:
                n += 1
                print(f"healed {deal.get('id')} → awaiting_first_inquiry")
        print(f"📎 heal-handoff: {n}件")
        return 0

    deals: list[dict] = []
    if args.deal_id:
        from jarvis_kurashift_re_inquiry import get_deal

        deals = [get_deal(sb, args.deal_id)]
    elif args.scan:
        deals = fetch_gate_candidates(sb, limit=args.limit)
    else:
        ap.print_help()
        return 2

    results: list[dict] = []
    c_pairs: list = []
    b_posted = 0
    for deal in deals:
        r = process_deal(
            sb,
            deal,
            st=st,
            post=args.post,
            dry_run=args.dry_run,
            force=args.force,
            run_a511=args.auto_a_send,
            post_b=b_posted < args.max_b,
            precheck_preview=bool(args.deal_id),
        )
        if (r.get("slack") or {}).get("ok"):
            b_posted += 1
        if "_c_pair" in r:
            c_pairs.append(r.pop("_c_pair"))
            r["lane"] = "C"
        results.append(r)
        extra = ""
        if r.get("skipped"):
            extra += f" skipped={r['skipped']}"
        if r.get("deferred"):
            extra += " deferred=1"
        if r.get("held"):
            extra += f" held={r['held']}"
        elif r.get("enqueue"):
            extra += f" queued={(r['enqueue'] or {}).get('job_id') or 'dry-run'}"
        if r.get("slack"):
            extra += f" slack_ok={r['slack'].get('ok')}"
        print(
            f"lane={r.get('lane')} {r.get('deal_id')} "
            f"{(r.get('title') or '')[:40]} — {r.get('reason')}{extra}"
        )

    # C ダイジェスト（1日1通）。2026-12-11〜 #report ではなく #ai-hub のスレッドへ（連携用）
    if c_pairs and args.post:
        if st.get("digest_c_date") == now_jst_date() and not args.force:
            print("C digest: already posted today")
        else:
            text = format_c_digest(c_pairs, detail=bool(args.c_list))
            pr = post_c_digest(st, text, dry_run=args.dry_run)
            print(f"C digest: {pr}")
            if pr.get("ok") and not args.dry_run:
                st["digest_c_date"] = now_jst_date()
                for deal, lane in c_pairs:
                    mark_deal_state(
                        st,
                        str(deal["id"]),
                        deal=deal,
                        lane="C",
                        c_digested_at=now_iso(),
                        reason=lane.get("reason"),
                    )

    if not args.dry_run:
        save_state(st)
    log_path = _write_log(results)
    print(f"📎 log: {log_path}")
    print(
        "KURASHIFT_RESULT:"
        + json.dumps(
            {
                "ok": True,
                "count": len(results),
                "lanes": {
                    "A": sum(1 for r in results if r.get("lane") == "A"),
                    "B": sum(1 for r in results if r.get("lane") == "B"),
                    "C": sum(1 for r in results if r.get("lane") == "C"),
                },
                "b_posted": b_posted,
                "b_deferred": sum(1 for r in results if r.get("deferred")),
            },
            ensure_ascii=False,
        )
    )
    return 0


def os_disabled() -> bool:
    import os

    if (os.environ.get("JARVIS_PROPERTY_GATE_DISABLE") or "").strip() == "1":
        return True
    st = load_state()
    return bool(st.get("disabled"))


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""KURASHIFT 物件自動クリーンアップ（候補一覧の鮮度維持・自然流出）。

仕様:
  - 候補一覧（status: info / viewing）から、賞味期限切れの案件を自動で「見送り（passed）」へ退避
  - 理由:
      1. 受付終了 / 商談中（即時退避）
      2. 30日以上未問合せ放置（自然退避）
      3. 14日以上放置 かつ 低スコア (<3.0)（早期退避）
  - 安全保護（絶対に退避しない対象）:
      - 問合せ中・送信済・返信あり（inquiry_status != none）
      - 明示的フォロー中（pursue: true）
      - GrokBot「聞く」判定物件（grok.listen_value == "聞く"）
      - 自分の問合せへの業者の返信の形の行は、点数・エリアでは退避しない（30日放置・受付終了は対象。2026-12-29）
  - 退避先は status = "passed"（見送りタブに残るため、過去データ・相場参照は100%可能）

Grok 依頼の時間切れ（アイテム813。既定は無効）:
  - inquiry_status=awaiting_grok のまま KURASHIFT_GROK_TIMEOUT_DAYS（または --grok-timeout-days）日を
    超えた物件を、自分で第一問合せする側（awaiting_first_inquiry）へ回す。
  - 日数の既定は 0（＝無効）。GHA の定時 --apply は、日数を明示するまで何も回さない。
    初回は --dry-run（--apply なし）の一覧を人が了承してから、日数を指定して --apply する。
  - 表・許可値・関数は変えない。回した物件は summary_json.grok_timeout_at が付く（二重に回さない）。

実行:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_cleanup.py
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_cleanup.py --apply
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_kurashift_deal_events import insert_deal_event  # noqa: E402
from jarvis_kurashift_re_inquiry import sb_client  # noqa: E402
from jarvis_kurashift_re_reply_shape import is_vendor_reply  # noqa: E402

UKETSUKE_SHURYO_MARKERS = ("※受付終了※", "＊受付終了＊", "*受付終了*", "商談中")
BOT_REPORT_MARKERS = ("[Grok部長]", "日報", "探索追報")

# 東海コア＋周辺のヒット語（area/title に無ければエリア外）
CORE_AREA_RE = re.compile(
    r"愛知|岐阜|三重|大阪|名古屋|岡崎|碧南|知多|安城|豊田|瀬戸|春日井|犬山|一宮|各務原|大垣|桑名|四日市|津|鈴鹿|門真|豊明|刈谷|西尾|蒲郡|半田|東海市|常滑|みよし|日進|長久手"
)

INQUIRY_ACTIVE_STATUSES = frozenset({
    "sending",
    "awaiting_reply",
    "awaiting_grok",
    "has_reply",
    "sent",
})


def is_active_inquiry(deal: dict[str, Any]) -> bool:
    inq = str(deal.get("inquiry_status") or "").strip()
    if not inq:
        sj = deal.get("summary_json") or {}
        if isinstance(sj, dict):
            inq = str(sj.get("inquiry_status") or "").strip()
    return inq in INQUIRY_ACTIVE_STATUSES


def is_grok_listen(deal: dict[str, Any]) -> bool:
    sj = deal.get("summary_json") or {}
    if not isinstance(sj, dict):
        return False
    grok = sj.get("grok") or {}
    if isinstance(grok, dict):
        return str(grok.get("listen_value") or "").strip() == "聞く"
    return False


def is_pursued(deal: dict[str, Any]) -> bool:
    sj = deal.get("summary_json") or {}
    if not isinstance(sj, dict):
        return False
    return bool(sj.get("pursue") or sj.get("user_confirmed"))


def is_out_of_target_area(deal: dict[str, Any]) -> bool:
    blob = f"{deal.get('area') or ''} {deal.get('title') or ''}"
    if not blob.strip():
        return True
    return not bool(CORE_AREA_RE.search(blob))


def check_cleanup_reason(
    deal: dict[str, Any],
    now: datetime.datetime,
    stale_days: int = 30,
    low_score_threshold: float = 4.0,
) -> tuple[str | None, str | None]:
    """案件が自動整理対象か判定。(reason_code, reason_label) を返す。"""
    # 安全ガード: 進行中・検討中・承認済案件は絶対に勝手に退避しない
    if deal.get("status") == "viewing":
        return None, None
    if is_active_inquiry(deal):
        return None, None
    if is_pursued(deal):
        return None, None
    if is_grok_listen(deal):
        return None, None

    title = str(deal.get("title") or "")
    if any(m in title for m in UKETSUKE_SHURYO_MARKERS):
        return "uketsuke_shuryo", "受付終了・商談中"

    if any(m in title for m in BOT_REPORT_MARKERS):
        return "bot_report", "Bot日報・連絡メール"

    # 業者の返信は値段も地名も書かれないことが多く、点数・エリアで落とすと返事を見落とす（アイテム740）
    if not is_vendor_reply(deal):
        if is_out_of_target_area(deal):
            return "out_of_area", "対象エリア外"

        score_val = deal.get("match_score")
        if score_val is None:
            return "low_score", "スコアなし"
        try:
            score = float(score_val)
            if score < low_score_threshold:
                return "low_score", f"低スコア({score:.1f}点 < {low_score_threshold}点)"
        except Exception:
            return "low_score", "低スコア"

    dt_str = deal.get("updated_at") or deal.get("created_at")
    age = 0
    if dt_str:
        try:
            dt = datetime.datetime.fromisoformat(str(dt_str).replace("Z", "+00:00"))
            age = (now - dt).days
        except Exception:
            pass

    if age >= stale_days:
        return "stale_30d", f"{stale_days}日放置"

    return None, None


def run_cleanup(
    sb: Any,
    *,
    dry_run: bool = True,
    stale_days: int = 30,
    low_score_threshold: float = 4.0,
    limit: int = 200,
) -> dict[str, Any]:
    now = datetime.datetime.now(datetime.timezone.utc)
    now_iso = now.isoformat()

    # 対象: 候補一覧の未処理 status (info)
    res = (
        sb.table("kurashift_re_deals")
        .select(
            "id, title, area, source, status, inquiry_status, match_score, updated_at, created_at, summary_json"
        )
        .in_("status", ["info"])
        .order("match_score", desc=False)
        .limit(500)
        .execute()
    )
    deals = res.data or []

    cleanup_targets: list[tuple[dict[str, Any], str, str]] = []
    reason_counts: dict[str, int] = {}

    for deal in deals:
        reason, label = check_cleanup_reason(
            deal,
            now,
            stale_days=stale_days,
            low_score_threshold=low_score_threshold,
        )
        if reason and label:
            cleanup_targets.append((deal, reason, label))
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

    targets_to_process = cleanup_targets[:limit] if limit > 0 else cleanup_targets

    print("📎 KURASHIFT 物件自動整理（クリーンアップ）")
    print(f"- 実行モード: {'[DRY-RUN 試行]' if dry_run else '[APPLY 本番適用]'}")
    print(f"- 候補全件: {len(deals)}件中、整理対象: {len(cleanup_targets)}件 (今回処理: {len(targets_to_process)}件)")
    for r_code, count in reason_counts.items():
        print(f"  · {r_code}: {count}件")

    if targets_to_process:
        print("\n■ 整理対象のサンプル (最大10件):")
        for deal, reason, label in targets_to_process[:10]:
            sc = deal.get("match_score")
            sc_str = f"{sc:.1f}点" if sc is not None else "なし"
            print(f"  · [{reason}] {deal.get('status')} / {sc_str} / {deal.get('title')[:45]}…")

    applied_count = 0
    errors: list[str] = []

    if not dry_run and targets_to_process:
        for deal, reason, label in targets_to_process:
            deal_id = deal["id"]
            prev_status = str(deal.get("status") or "info")
            sj = deal.get("summary_json") or {}
            if not isinstance(sj, dict):
                sj = {}
            else:
                sj = dict(sj)

            sj["pursue_exclude"] = True
            sj["auto_cleanup_at"] = now_iso
            sj["auto_cleanup_reason"] = reason

            try:
                sb.table("kurashift_re_deals").update({
                    "status": "passed",
                    "summary_json": sj,
                    "updated_at": now_iso,
                }).eq("id", deal_id).execute()

                insert_deal_event(
                    sb,
                    deal_id=deal_id,
                    event_type="review_pass",
                    actor="system",
                    from_status=prev_status,
                    to_status="passed",
                    summary=f"自動整理（{label}）",
                    payload={"action": "auto_cleanup", "reason": reason},
                    occurred_at=now_iso,
                )
                applied_count += 1
                try:  # 段階（依頼デッキ）。失敗しても整理を止めない
                    from jarvis_deal_stage import safe_set_stage

                    safe_set_stage(deal_id, "passed", actor="jarvis_kurashift_re_cleanup", note=f"auto_cleanup:{reason}")
                except Exception as se:  # noqa: BLE001
                    print(f"# deal_stage import/書き込み失敗: {type(se).__name__}")
            except Exception as e:
                errors.append(f"{deal_id}: {e}")

        print(f"\n✅ 整理完了: {applied_count}件を見送り（passed）へ退避しました。")
        if errors:
            print(f"⚠️ エラー件数: {len(errors)}件")

    return {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "scanned_deals": len(deals),
        "target_count": len(cleanup_targets),
        "applied_count": applied_count,
        "reason_counts": reason_counts,
        "errors": errors,
    }


GROK_TIMEOUT_ENV = "KURASHIFT_GROK_TIMEOUT_DAYS"


def _parse_dt(value: Any) -> datetime.datetime | None:
    if not value:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def resolve_grok_timeout_days(cli_value: int | None) -> int:
    """日数の決め方。CLI > 環境変数 > 既定0（無効）。数でない・負の値は無効（0）。"""
    if cli_value is not None:
        return max(int(cli_value), 0)
    raw = (os.environ.get(GROK_TIMEOUT_ENV) or "").strip()
    try:
        return max(int(raw), 0) if raw else 0
    except ValueError:
        return 0


def _last_grok_handoff_at(sb: Any, deal: dict[str, Any]) -> datetime.datetime | None:
    """最後の Grok 依頼の日時。イベントの読取に失敗したら例外を投げる（無いものとは扱わない）。"""
    res = (
        sb.table("kurashift_re_deal_events")
        .select("occurred_at")
        .eq("deal_id", deal["id"])
        .eq("event_type", "grok_handoff_sent")
        .order("occurred_at", desc=True)
        .limit(1)
        .execute()
    )
    rows = res.data or []
    if rows:
        return _parse_dt(rows[0].get("occurred_at"))
    sj = deal.get("summary_json") or {}
    return _parse_dt(deal.get("inquiry_sent_at") or (sj.get("inquiry_sent_at") if isinstance(sj, dict) else None))


def expire_awaiting_grok(
    sb: Any,
    *,
    days: int,
    apply: bool = False,
    limit: int = 200,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    """awaiting_grok が days 日を超えた物件を awaiting_first_inquiry へ回す。

    days<=0 は無効（何も読まず何も書かない）。apply=False は一覧だけ（書かない）。
    根拠の日時が分からない物件・イベントの読取に失敗した物件は回さない（skipped に数える）。
    """
    out: dict[str, Any] = {
        "enabled": days > 0, "days": days, "apply": apply,
        "targets": [], "applied": 0, "skipped": {}, "errors": [],
    }
    if days <= 0:
        return out
    now = now or datetime.datetime.now(datetime.timezone.utc)
    now_iso = now.isoformat()

    def skip(reason: str) -> None:
        out["skipped"][reason] = out["skipped"].get(reason, 0) + 1

    res = (
        sb.table("kurashift_re_deals")
        .select("id, title, status, inquiry_status, inquiry_sent_at, summary_json")
        .eq("inquiry_status", "awaiting_grok")
        .in_("status", ["info", "viewing"])
        .limit(500)
        .execute()
    )
    for deal in res.data or []:
        sj = deal.get("summary_json")
        sj = dict(sj) if isinstance(sj, dict) else {}
        try:
            last = _last_grok_handoff_at(sb, deal)
        except Exception:
            skip("event_read_failed")
            continue
        if last is None:
            skip("no_handoff_date")
            continue
        done_at = _parse_dt(sj.get("grok_timeout_at"))
        if done_at is not None and done_at >= last:
            skip("already_expired")
            continue
        age = (now - last).days
        if age < days:
            skip("within_days")
            continue
        if len(out["targets"]) >= (limit if limit > 0 else 10**9):
            skip("over_limit")
            continue
        out["targets"].append({
            "id": deal["id"], "title": deal.get("title"), "status": deal.get("status"),
            "last_handoff_at": last.isoformat(), "days": age,
        })
        if not apply:
            continue
        sj.update({
            "grok_timeout_at": now_iso,
            "grok_timeout_from": "awaiting_grok",
            "awaiting_kurashift_first_inquiry": True,
            "s1_inquiry_action": "grok_timeout",
        })
        try:
            # 読んだ時から変わっていた（返信が来た等）なら当たらないよう、元の値も条件にする
            upd = (
                sb.table("kurashift_re_deals")
                .update({"inquiry_status": "awaiting_first_inquiry", "summary_json": sj, "updated_at": now_iso})
                .eq("id", deal["id"])
                .eq("inquiry_status", "awaiting_grok")
                .execute()
            )
            if not (getattr(upd, "data", None) or []):
                skip("changed_meanwhile")
                out["targets"].pop()
                continue
            insert_deal_event(
                sb,
                deal_id=deal["id"],
                event_type="grok_handoff_ready",
                actor="grok_timeout",
                summary=f"Grok 依頼が{days}日返らず → 自分で第一問合せ待ちへ",
                from_status="awaiting_grok",
                to_status="awaiting_first_inquiry",
                payload={"days": days, "last_handoff_at": last.isoformat()},
                occurred_at=now_iso,
            )
            out["applied"] += 1
            try:  # 段階（依頼デッキ）。失敗しても止めない
                from jarvis_deal_stage import safe_set_stage

                safe_set_stage(deal["id"], "candidate", actor="jarvis_kurashift_re_cleanup", note="grok_timeout")
            except Exception as se:  # noqa: BLE001
                print(f"# deal_stage import/書き込み失敗: {type(se).__name__}")
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{deal['id']}: {type(e).__name__}")
    return out


def write_grok_timeout_list(result: dict[str, Any], path: str) -> None:
    """一覧（物件名つき）を、リポの外のファイルへ書く。標準出力には物件名を出さない。"""
    lines = [
        f"# awaiting_grok 時間切れ {'適用' if result.get('apply') else 'dry-run'}一覧（{result.get('days')}日）",
        "",
        f"- 対象 {len(result['targets'])}件 / 適用 {result['applied']}件 / 見送り {result['skipped']}",
        "",
        "| id | status | 最後の依頼 | 経過日 | 物件名 |",
        "|---|---|---|---|---|",
    ]
    for t in result["targets"]:
        title = str(t.get("title") or "").replace("|", "/")
        lines.append(f"| {t['id']} | {t['status']} | {str(t['last_handoff_at'])[:10]} | {t['days']} | {title} |")
    Path(path).expanduser().write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="KURASHIFT stale deal auto cleanup")
    ap.add_argument("--apply", action="store_true", help="実際に DB を更新して退避")
    ap.add_argument("--stale-days", type=int, default=30, help="放置日数（既定30日）")
    ap.add_argument("--low-score-threshold", type=float, default=4.0, help="低スコア閾値（既定4.0点）")
    ap.add_argument("--limit", type=int, default=200, help="1回の最大処理件数（既定200件）")
    ap.add_argument(
        "--grok-timeout-days", type=int, default=None,
        help=f"awaiting_grok の時間切れ日数。未指定は環境変数 {GROK_TIMEOUT_ENV}、それも無ければ無効（0）",
    )
    ap.add_argument(
        "--grok-timeout-list", default="",
        help="時間切れ一覧（物件名つき）を書くファイル（リポの外を指定。標準出力には物件名を出さない）",
    )
    args = ap.parse_args()

    sb = sb_client()
    res = run_cleanup(
        sb,
        dry_run=not args.apply,
        stale_days=args.stale_days,
        low_score_threshold=args.low_score_threshold,
        limit=args.limit,
    )
    gdays = resolve_grok_timeout_days(args.grok_timeout_days)
    g = expire_awaiting_grok(sb, days=gdays, apply=args.apply, limit=args.limit)
    if g["enabled"]:
        print(
            f"⏱ awaiting_grok 時間切れ({gdays}日): 対象{len(g['targets'])}件 / 適用{g['applied']}件 / 見送り{g['skipped']}"
            f" ({'APPLY' if args.apply else 'DRY-RUN'})"
        )
        if args.grok_timeout_list:
            write_grok_timeout_list(g, args.grok_timeout_list)
    res["grok_timeout"] = {k: v for k, v in g.items() if k != "targets"} | {"target_count": len(g["targets"])}
    if g["errors"]:
        res["ok"] = False
    print("KURASHIFT_RESULT:" + json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

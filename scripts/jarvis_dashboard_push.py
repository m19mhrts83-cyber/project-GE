#!/usr/bin/env python3
"""
Jarvis: ローカル queue / situation_watch を jarvis-dashboard（Supabase）へ upsert。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python scripts/jarvis_dashboard_push.py
  python scripts/jarvis_dashboard_push.py --triage-only
  python scripts/jarvis_dashboard_push.py --watch-only

要: JARVIS_SUPABASE_URL + JARVIS_SUPABASE_SERVICE_ROLE_KEY
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from supabase import create_client

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE = REPO / ".jarvis_state"
QUEUE_PATH = STATE / "night_triage" / "queue.json"
WATCH_PATH = STATE / "situation_watch.json"
WATCH_SCRIPT = REPO / "scripts" / "jarvis_situation_watch.py"


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def dedupe_rows_by_id(
    rows: list[dict[str, Any]], *, id_key: str = "id", label: str = "rows"
) -> list[dict[str, Any]]:
    """同一 id が1バッチに複数あると Postgres 21000（ON CONFLICT 二重更新）になるため排除。後勝ち。"""
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    skipped_empty = 0
    for row in rows:
        iid = str(row.get(id_key) or "").strip()
        if not iid:
            skipped_empty += 1
            continue
        if iid not in by_id:
            order.append(iid)
        by_id[iid] = row
    out = [by_id[i] for i in order]
    dropped = len(rows) - len(out) - skipped_empty
    if dropped > 0 or skipped_empty:
        print(
            f"# dedupe {label}: kept={len(out)} dropped_dup={dropped} empty_id={skipped_empty}",
            file=sys.stderr,
        )
    return out


def client():
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit(
            "JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が未設定です。"
            " .env.jarvis_private に追記してください（service_role は Dashboard → API）。"
        )
    return create_client(url, key)


def refresh_watch() -> None:
    py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    import subprocess

    exe = str(py) if py.is_file() else sys.executable
    subprocess.run([exe, str(WATCH_SCRIPT)], cwd=str(REPO), check=False, timeout=60)


def _clean_nul(val: Any) -> Any:
    if isinstance(val, str):
        return val.replace("\x00", "")
    if isinstance(val, dict):
        return {k: _clean_nul(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_clean_nul(x) for x in val]
    return val


# Mac push で消すと #consult メール要対応が毎回「未投稿」に戻り連投になる（317 FB 10/28・10/30）
KEEP_PAYLOAD_PREFIXES = ("slack_ma_", "gmail_read_")


def keep_remote_payload_meta(
    payload: dict[str, Any], remote_payload: dict[str, Any], keep: tuple[str, ...]
) -> dict[str, Any]:
    """Web／Slack 投稿側で付けた payload メタを Mac の上書きから守る。"""
    for k, v in remote_payload.items():
        if v is None:
            continue
        if k in keep or k.startswith(KEEP_PAYLOAD_PREFIXES):
            payload[k] = v
    return payload


def push_triage(sb) -> int:
    if not QUEUE_PATH.is_file():
        print("# triage: queue.json なし", file=sys.stderr)
        return 0
    data = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    items = data.get("items") or []
    # Web で閉じた行（sent/skipped/snoozed/done）を Mac push で pending に戻さない。
    # Web で保存した draft_text / payload メタも潰さない。
    PROTECTED = {"sent", "skipped", "snoozed", "done", "todoist"}
    KEEP_PAYLOAD = (
        "sent_at",
        "gmail_sent_id",
        "gmail_sent_thread_id",
        "yoritoori_appended",
        "yoritoori_appended_at",
        "web_draft_saved_at",
        "mailbox_account",  # m19m 宛（admin 受信箱）の読む先。Mac の admin 固定で落とさない（アイテム443）
    )
    remote_by_id: dict[str, dict[str, Any]] = {}
    ids = [str(it.get("id") or "").strip() for it in items if str(it.get("id") or "").strip()]
    try:
        for i in range(0, len(ids), 80):
            chunk_ids = ids[i : i + 80]
            r = (
                sb.table("triage_items")
                .select("id,status,kind,account,draft_text,payload,updated_at")
                .in_("id", chunk_ids)
                .execute()
            )
            for x in r.data or []:
                remote_by_id[str(x["id"])] = x
    except Exception as e:
        print(f"# triage protected merge skipped: {e}", file=sys.stderr)
    rows: list[dict[str, Any]] = []
    for it in items:
        iid = str(it.get("id") or "").strip()
        if not iid:
            continue
        st = it.get("status") or "pending"
        remote = remote_by_id.get(iid) or {}
        remote_st = str(remote.get("status") or "")
        if st == "pending" and remote_st in PROTECTED:
            st = remote_st
        payload = {
            k: it.get(k)
            for k in (
                "reason",
                "draft_gemini",
                "draft_cursor",
                "message_id_header",
                "engine",
                "draft_rules",
                "thread_context",
                "original_body_version",
                "original_body_complete",
                "original_body_length",
                "original_body_truncated",
            )
            if it.get(k) is not None
        }
        remote_payload = remote.get("payload") if isinstance(remote.get("payload"), dict) else {}
        keep_remote_payload_meta(payload, remote_payload, KEEP_PAYLOAD)
        # 宛先が m19m（admin へ転送で届いた物）は account=m19m を保つ。Mac の account=admin 固定で上書きしない
        account = it.get("account") or None
        kind = it.get("kind") or "mail"
        if (account or "admin") == "admin":
            if remote.get("account") == "m19m":
                account = "m19m"
                if remote.get("kind") == "mail":
                    kind = "mail"
            elif it.get("to_account") == "m19m":
                from jarvis_mail_account import row_fields

                account, kind, _mb = row_fields("m19m", kind, it.get("from_email") or "", it.get("subject") or "")
        if account == "m19m":
            payload["mailbox_account"] = "admin"
        draft_text = it.get("draft_text") or None
        if remote_payload.get("web_draft_saved_at") and remote.get("draft_text"):
            draft_text = remote.get("draft_text")
        rows.append(
            _clean_nul(
                {
                    "id": iid,
                    "lane": it.get("lane") or "partner",
                    "kind": kind,
                    "status": st,
                    "partner": it.get("partner") or None,
                    "folder": it.get("folder") or None,
                    "subject": it.get("subject") or None,
                    "received_at": it.get("received_at") or None,
                    "summary": it.get("summary") or None,
                    "draft_text": draft_text,
                    "original_body": (str(it.get("original_body") or "")) or None,
                    "priority": it.get("priority") or None,
                    "channel": it.get("channel") or None,
                    "account": account,
                    "gmail_thread_id": it.get("gmail_thread_id") or None,
                    "gmail_message_id": it.get("gmail_message_id") or None,
                    "from_email": it.get("from_email") or None,
                    "seq": it.get("seq"),
                    "payload": payload,
                    "updated_at": it.get("updated_at") or now_iso(),
                }
            )
        )
    rows = dedupe_rows_by_id(rows, label="triage")
    if not rows:
        print("# triage: 0 rows", file=sys.stderr)
        return 0
    # chunk upsert
    n = 0
    for i in range(0, len(rows), 50):
        chunk = rows[i : i + 50]
        sb.table("triage_items").upsert(chunk, on_conflict="id").execute()
        n += len(chunk)
    sb.table("sync_meta").upsert(
        {"key": "triage_pushed_at", "value": now_iso(), "updated_at": now_iso()},
        on_conflict="key",
    ).execute()
    sb.table("sync_meta").upsert(
        [
            {"key": "mac_triage_pushed_at", "value": now_iso(), "updated_at": now_iso()},
            {"key": "triage_source", "value": "mac", "updated_at": now_iso()},
        ],
        on_conflict="key",
    ).execute()
    print(f"# triage upserted {n}", file=sys.stderr)
    return n


def push_watch(sb) -> int:
    refresh_watch()
    if not WATCH_PATH.is_file():
        print("# watch: situation_watch.json なし", file=sys.stderr)
        return 0
    data = json.loads(WATCH_PATH.read_text(encoding="utf-8"))
    items = data.get("items") or []
    # Web アーカイブを Mac push で潰さない（ローカル archived は優先）
    # never_archive / recent_fixes の確認状態は remote を優先マージ
    remote_by_id: dict[str, Any] = {}
    try:
        r = (
            sb.table("watch_status")
            .select("id,status,archived_at,payload")
            .execute()
        )
        remote_by_id = {x["id"]: x for x in (r.data or [])}
    except Exception as e:
        print(f"# watch remote merge skipped: {e}", file=sys.stderr)
    rows = []
    for it in items:
        iid = str(it.get("id") or "").strip()
        if not iid:
            continue
        # gha:ops_fail_watch のアイテム（gha_workflow_fail 等）は jarvis_ops_fail_watch.py が直接管理するので上書きしない
        if str(it.get("source") or "").startswith("gha:ops_fail_watch") or iid in (
            "gha_workflow_fail",
            "vercel_deploy",
            "ops_fix_notice",
            "vercel_deploy_fail",
        ):
            continue
        payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
        payload = dict(payload)
        remote = remote_by_id.get(iid) or {}
        remote_pl = remote.get("payload") if isinstance(remote.get("payload"), dict) else {}
        never_archive = bool(payload.get("never_archive") or remote_pl.get("never_archive"))
        if never_archive:
            payload["never_archive"] = True

        # merge confirm statuses from remote recent_fixes
        local_fixes = list(payload.get("recent_fixes") or [])
        remote_fixes = list(remote_pl.get("recent_fixes") or [])
        remote_status = {
            str(f.get("id")): f
            for f in remote_fixes
            if isinstance(f, dict) and f.get("id")
        }
        merged_fixes = []
        seen_ids: set[str] = set()
        for f in local_fixes:
            if not isinstance(f, dict):
                continue
            fid = str(f.get("id") or "")
            row = dict(f)
            if fid and fid in remote_status:
                rs = remote_status[fid]
                if rs.get("status") in ("confirmed", "disputed", "pending_confirm"):
                    row["status"] = rs.get("status")
                    if rs.get("confirmed_at"):
                        row["confirmed_at"] = rs.get("confirmed_at")
                    if rs.get("batch_id"):
                        row["batch_id"] = rs.get("batch_id")
                    if rs.get("learn_key") and not row.get("learn_key"):
                        row["learn_key"] = rs.get("learn_key")
            merged_fixes.append(row)
            if fid:
                seen_ids.add(fid)
        for fid, rf in remote_status.items():
            if fid not in seen_ids and rf.get("status") in (
                "confirmed",
                "disputed",
                "pending_confirm",
            ):
                merged_fixes.append(rf)
        if merged_fixes:
            payload["recent_fixes"] = merged_fixes[-40:]
            payload["pending_confirm_count"] = sum(
                1
                for f in merged_fixes
                if isinstance(f, dict)
                and (
                    str(f.get("status") or "pending_confirm") == "pending_confirm"
                )
                and not (
                    str(payload.get("dashboard_ack_batch_id") or "")
                    and str(f.get("batch_id") or payload.get("review_batch_id") or "")
                    == str(payload.get("dashboard_ack_batch_id") or "")
                )
            )
            # ローカル changelog にも確認状態を反映（再適用・pending 表示のずれ防止）
            try:
                cl_path = STATE / "zaim_watch_changelog.json"
                if cl_path.is_file():
                    cl = json.loads(cl_path.read_text(encoding="utf-8"))
                    by_id = {
                        str(f.get("id")): f
                        for f in merged_fixes
                        if isinstance(f, dict) and f.get("id")
                    }
                    changed = False
                    for e in cl.get("entries") or []:
                        fid = str(e.get("id") or "")
                        if fid in by_id and by_id[fid].get("status") in (
                            "confirmed",
                            "disputed",
                            "pending_confirm",
                        ):
                            rs = by_id[fid]
                            if e.get("status") != rs.get("status"):
                                e["status"] = rs.get("status")
                                if rs.get("confirmed_at"):
                                    e["confirmed_at"] = rs.get("confirmed_at")
                                changed = True
                            if rs.get("batch_id") and e.get("batch_id") != rs.get("batch_id"):
                                e["batch_id"] = rs.get("batch_id")
                                changed = True
                            if rs.get("learn_key") and not e.get("learn_key"):
                                e["learn_key"] = rs.get("learn_key")
                                changed = True
                    if changed:
                        cl["updated_at"] = now_iso()
                        cl_path.write_text(
                            json.dumps(cl, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
            except Exception as e:
                print(f"# changelog sync skipped: {e}", file=sys.stderr)

        # Zaim: ホーム「直したよ（財務）」の確認済みを Mac push で潰さない
        if iid == "zaim_quality":
            remote_ack = remote_pl.get("dashboard_ack_batch_id")
            local_ack = payload.get("dashboard_ack_batch_id")
            batch = payload.get("review_batch_id") or remote_pl.get("review_batch_id")
            ack = remote_ack or local_ack
            if ack:
                payload["dashboard_ack_batch_id"] = ack
            if batch:
                payload["review_batch_id"] = batch
            if remote_pl.get("acknowledged_at") and not payload.get("acknowledged_at"):
                payload["acknowledged_at"] = remote_pl.get("acknowledged_at")
            pending_after = int(payload.get("pending_confirm_count") or 0)
            # 新しい確認待ちがあればピンを再表示。無ければダッシュボード確認を尊重
            if pending_after > 0 and (not ack or not batch or str(ack) != str(batch)):
                payload["show_banner"] = True
            elif ack and batch and str(ack) == str(batch):
                payload["show_banner"] = False
            elif remote_pl.get("show_banner") is False:
                payload["show_banner"] = False
            try:
                rb_path = STATE / "zaim_review_batch.json"
                if rb_path.is_file() and ack:
                    rb = json.loads(rb_path.read_text(encoding="utf-8"))
                    if rb.get("dashboard_ack_batch_id") != ack:
                        rb["dashboard_ack_batch_id"] = ack
                        if str(rb.get("batch_id") or "") == str(ack):
                            rb["show_banner"] = False
                        rb_path.write_text(
                            json.dumps(rb, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
            except Exception as e:
                print(f"# zaim review batch ack sync skipped: {e}", file=sys.stderr)

            # ダッシュボード費目反映キュー: remote queued を Mac push で消さない
            remote_pending = remote_pl.get("pending_category_applies") or []
            local_pending = payload.get("pending_category_applies") or []
            if isinstance(remote_pending, list):
                by_id: dict[str, dict[str, Any]] = {}
                for p in local_pending:
                    if isinstance(p, dict) and p.get("id"):
                        by_id[str(p["id"])] = p
                for p in remote_pending:
                    if isinstance(p, dict) and p.get("id"):
                        cur = by_id.get(str(p["id"]))
                        st = str(p.get("status") or "")
                        if cur and str(cur.get("status") or "") in (
                            "applied",
                            "failed",
                        ):
                            continue
                        if st in ("queued", "applying") or not cur:
                            by_id[str(p["id"])] = p
                if by_id:
                    payload["pending_category_applies"] = list(by_id.values())[-50:]

            # category_reviews の pending_apply フラグを remote から引き継ぐ
            remote_reviews = remote_pl.get("category_reviews") or []
            local_reviews = payload.get("category_reviews") or []
            if isinstance(remote_reviews, list) and isinstance(local_reviews, list):
                remote_by_key = {
                    str(r.get("row_key") or ""): r
                    for r in remote_reviews
                    if isinstance(r, dict) and r.get("row_key")
                }
                merged_reviews = []
                for r in local_reviews:
                    if not isinstance(r, dict):
                        continue
                    rk = str(r.get("row_key") or "")
                    rr = remote_by_key.get(rk)
                    if rr and rr.get("pending_apply"):
                        r = {**r, **{k: rr[k] for k in (
                            "pending_apply",
                            "pending_category",
                            "pending_genre",
                        ) if k in rr}}
                    merged_reviews.append(r)
                payload["category_reviews"] = merged_reviews

        # ETC: ダッシュボードの「確認しました」を Mac push で潰さない
        if iid == "etc_mileage":
            remote_ack = remote_pl.get("dashboard_ack_target_month")
            local_ack = payload.get("dashboard_ack_target_month")
            ack = remote_ack or local_ack
            if ack:
                payload["dashboard_ack_target_month"] = ack
            rs = payload.get("rebate_summary") if isinstance(payload.get("rebate_summary"), dict) else {}
            target = rs.get("target_month")
            payload["show_banner"] = bool(
                target and rs.get("rebate_yen") is not None and ack != target
            )
            # Mac state にも ack を寄せる（次回 eval 用）
            try:
                etc_path = STATE / "etc_monthly.json"
                if etc_path.is_file() and ack:
                    etc = json.loads(etc_path.read_text(encoding="utf-8"))
                    if etc.get("dashboard_ack_target_month") != ack:
                        etc["dashboard_ack_target_month"] = ack
                        etc_path.write_text(
                            json.dumps(etc, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
            except Exception as e:
                print(f"# etc ack sync skipped: {e}", file=sys.stderr)

        # Vポイント: 同様に ack を保持
        if iid == "vpoint":
            remote_ack = remote_pl.get("dashboard_ack_target_month")
            local_ack = payload.get("dashboard_ack_target_month")
            ack = remote_ack or local_ack
            if ack:
                payload["dashboard_ack_target_month"] = ack
            gs = (
                payload.get("grant_summary")
                if isinstance(payload.get("grant_summary"), dict)
                else {}
            )
            target = gs.get("target_month")
            payload["show_banner"] = bool(
                target and gs.get("total_pt") is not None and ack != target
            )
            try:
                vp_path = STATE / "vpoint_monthly.json"
                if vp_path.is_file() and ack:
                    vp = json.loads(vp_path.read_text(encoding="utf-8"))
                    if vp.get("dashboard_ack_target_month") != ack:
                        vp["dashboard_ack_target_month"] = ack
                        vp_path.write_text(
                            json.dumps(vp, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
            except Exception as e:
                print(f"# vpoint ack sync skipped: {e}", file=sys.stderr)

        # Grandole 家賃ステップ: ack を保持
        if iid == "rent_step":
            remote_ack = remote_pl.get("dashboard_ack_target_month")
            local_ack = payload.get("dashboard_ack_target_month")
            ack = remote_ack or local_ack
            if ack:
                payload["dashboard_ack_target_month"] = ack
            rs = (
                payload.get("rent_summary")
                if isinstance(payload.get("rent_summary"), dict)
                else {}
            )
            target = payload.get("target_month") or rs.get("target_month")
            actionable = bool(
                rs.get("actionable")
                or int(rs.get("overdue_count") or 0) > 0
                or int(rs.get("changed_count") or 0) > 0
            )
            payload["show_banner"] = bool(target and actionable and ack != target)
            try:
                rs_path = STATE / "rent_step_monthly.json"
                if rs_path.is_file() and ack:
                    rst = json.loads(rs_path.read_text(encoding="utf-8"))
                    if rst.get("dashboard_ack_target_month") != ack:
                        rst["dashboard_ack_target_month"] = ack
                        rs_path.write_text(
                            json.dumps(rst, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
            except Exception as e:
                print(f"# rent_step ack sync skipped: {e}", file=sys.stderr)

        # カード引落: due 単位 ack（汎用7日 ack は使わない）
        if iid == "card_debit_watch":
            remote_ack = remote_pl.get("dashboard_ack_due")
            local_ack = payload.get("dashboard_ack_due")
            ack = remote_ack or local_ack
            if ack:
                payload["dashboard_ack_due"] = ack
            olive = (
                payload.get("olive_infinite")
                if isinstance(payload.get("olive_infinite"), dict)
                else {}
            )
            due = str(payload.get("due_date") or olive.get("due_date") or "")[:10]
            settled = str(payload.get("settled_due") or "")[:10]
            emphasize = str(it.get("level") or "") in ("warn", "attention")
            if settled and due and settled == due:
                payload["show_banner"] = False
            elif emphasize and due and ack and str(ack)[:10] == due:
                payload["show_banner"] = False
            elif emphasize:
                payload["show_banner"] = True
            try:
                cd_path = STATE / "card_debit_watch.json"
                if cd_path.is_file() and ack:
                    cd = json.loads(cd_path.read_text(encoding="utf-8"))
                    if cd.get("dashboard_ack_due") != ack:
                        cd["dashboard_ack_due"] = ack
                        cd_path.write_text(
                            json.dumps(cd, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
            except Exception as e:
                print(f"# card_debit ack sync skipped: {e}", file=sys.stderr)

        # 汎用「確認した」user_ack（指紋一致＋静穏期間）を Mac push で潰さない
        try:
            scripts_dir = str(Path(__file__).resolve().parent)
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            from jarvis_watch_user_ack import merge_user_ack_into_payload

            payload = merge_user_ack_into_payload(
                iid,
                payload,
                level=str(it.get("level") or ""),
                summary=str(it.get("summary") or ""),
                remote_payload=remote_pl,
            )
        except Exception as e:
            print(f"# user_ack merge skip {iid}: {e}", file=sys.stderr)

        # Web側でキューイングされた cursor_ask / ワーカー状態を Mac push で潰さない
        for k in ("cursor_ask", "cursor_ops_fix", "mac_recipe"):
            if k in remote_pl and k not in payload:
                payload[k] = remote_pl[k]

        # 要フォロー→Todoist 同期が書いた導線・表示学習を Mac push で潰さない
        for k in (
            "todoist_task_id",
            "todoist_url",
            "todoist_synced_at",
            "todoist_complete_requested",
            "ack_source",
            "display_hints",
        ):
            if k in remote_pl and k not in payload:
                payload[k] = remote_pl[k]
            elif k == "display_hints" and isinstance(remote_pl.get("display_hints"), dict):
                # ローカル payload に無いキーだけ remote から補完
                local_dh = payload.get("display_hints")
                if not isinstance(local_dh, dict):
                    payload["display_hints"] = dict(remote_pl["display_hints"])
                else:
                    for dk, dv in remote_pl["display_hints"].items():
                        if dk not in local_dh:
                            local_dh[dk] = dv
                    payload["display_hints"] = local_dh

        st = it.get("status") or "active"
        arch_at = it.get("archived_at")
        if never_archive:
            st = "active"
            arch_at = None
        elif st != "archived" and remote.get("status") == "archived":
            st = "archived"
            arch_at = remote.get("archived_at")
        rows.append(
            {
                "id": iid,
                "title": it.get("title") or iid,
                "category": it.get("category") or None,
                "level": it.get("level") or "info",
                "summary": it.get("summary") or None,
                "detail": it.get("detail") or None,
                "source": it.get("source") or None,
                "cursor_prompt": it.get("cursor_prompt") or None,
                "status": st,
                "archived_at": arch_at,
                "checked_at": it.get("checked_at"),
                "payload": payload,
                "updated_at": now_iso(),
            }
        )
    rows = dedupe_rows_by_id(rows, label="watch")
    if not rows:
        return 0
    sb.table("watch_status").upsert(rows, on_conflict="id").execute()
    sb.table("sync_meta").upsert(
        [
            {"key": "watch_pushed_at", "value": now_iso(), "updated_at": now_iso()},
            {"key": "watch_source", "value": "mac", "updated_at": now_iso()},
        ],
        on_conflict="key",
    ).execute()
    print(f"# watch upserted {len(rows)}", file=sys.stderr)
    return len(rows)


def push_other_mail_digest(sb=None) -> int:
    """パートナー以外メールのダイジェストを sync_meta へ。失敗しても 0。"""
    import subprocess

    py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    exe = str(py) if py.is_file() else sys.executable
    try:
        r = subprocess.run(
            [exe, str(REPO / "scripts" / "jarvis_other_mail_digest.py"), "--push", "--reclassify"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=120,
            env=os.environ.copy(),
        )
        print(r.stderr or "", file=sys.stderr, end="")
        if r.returncode == 0:
            return 1
        print(f"# other_mail_digest failed rc={r.returncode}", file=sys.stderr)
    except Exception as e:
        print(f"# other_mail_digest failed: {e}", file=sys.stderr)
    return 0


def push_openchat_digest() -> int:
    """815 オプチャ有益ダイジェスト。失敗しても 0。"""
    import subprocess

    py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    exe = str(py) if py.is_file() else sys.executable
    try:
        r = subprocess.run(
            [exe, str(REPO / "scripts" / "jarvis_openchat_digest.py"), "--push"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=180,
            env=os.environ.copy(),
        )
        print(r.stderr or "", file=sys.stderr, end="")
        print(r.stdout or "", file=sys.stderr, end="")
        if r.returncode == 0:
            return 1
        print(f"# openchat_digest failed rc={r.returncode}", file=sys.stderr)
    except Exception as e:
        print(f"# openchat_digest failed: {e}", file=sys.stderr)
    return 0


def push_openchat_thread_health() -> int:
    """スレッド取得健全性。失敗しても 0。"""
    import subprocess

    py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    exe = str(py) if py.is_file() else sys.executable
    try:
        r = subprocess.run(
            [
                exe,
                str(REPO / "scripts" / "jarvis_openchat_thread_health.py"),
                "--push",
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=180,
            env=os.environ.copy(),
        )
        print(r.stderr or "", file=sys.stderr, end="")
        print(r.stdout or "", file=sys.stderr, end="")
        if r.returncode == 0:
            return 1
        print(f"# openchat_thread_health failed rc={r.returncode}", file=sys.stderr)
    except Exception as e:
        print(f"# openchat_thread_health failed: {e}", file=sys.stderr)
    return 0


def push_lanes_finance_subscriptions() -> tuple[int, int, int, int]:
    """サブプロセスで lanes / finance / subscriptions / occupancy を集約＋push。失敗しても 0。"""
    import subprocess

    py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    exe = str(py) if py.is_file() else sys.executable
    cards_n = fin_n = sub_n = occ_n = 0
    try:
        # 機械的大量カードは出さない。要約確認テーマ + Gemini 処置要約
        r = subprocess.run(
            [exe, str(REPO / "scripts" / "jarvis_lane_digest.py"), "--push"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=180,
        )
        print(r.stderr or "", file=sys.stderr, end="")
        if r.returncode == 0:
            cards_n = 1
        r2 = subprocess.run(
            [
                exe,
                str(REPO / "scripts" / "jarvis_dashboard_lanes.py"),
                "--action-summary",
                "--push",
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=300,
            env=os.environ.copy(),
        )
        print(r2.stderr or "", file=sys.stderr, end="")
        if r2.returncode == 0:
            cards_n = max(cards_n, 1)
    except Exception as e:
        print(f"# lane digest / action_summary push failed: {e}", file=sys.stderr)
    try:
        r = subprocess.run(
            [exe, str(REPO / "scripts" / "jarvis_lane_log_flush.py")],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=60,
        )
        print(r.stderr or "", file=sys.stderr, end="")
        print(r.stdout or "", file=sys.stderr, end="")
    except Exception as e:
        print(f"# lane log flush failed: {e}", file=sys.stderr)
    try:
        r = subprocess.run(
            [exe, str(REPO / "scripts" / "jarvis_finance_metrics.py"), "--push"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=120,
        )
        print(r.stderr or "", file=sys.stderr, end="")
        if r.returncode == 0:
            fin_n = 1
    except Exception as e:
        print(f"# finance push failed: {e}", file=sys.stderr)
    try:
        r = subprocess.run(
            [exe, str(REPO / "scripts" / "jarvis_subscriptions_push.py"), "--push"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=60,
        )
        print(r.stderr or "", file=sys.stderr, end="")
        if r.returncode == 0:
            sub_n = 1
    except Exception as e:
        print(f"# subscriptions push failed: {e}", file=sys.stderr)
    try:
        r = subprocess.run(
            [
                exe,
                str(REPO / "scripts" / "jarvis_property_occupancy_from_mail.py"),
                "--push",
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=120,
        )
        print(r.stderr or "", file=sys.stderr, end="")
        if r.returncode == 0:
            occ_n = 1
            print(r.stdout or "", file=sys.stderr, end="")
    except Exception as e:
        print(f"# occupancy mail failed: {e}", file=sys.stderr)
    # 118 号室入居台帳: 送金明細で月の入居を確定（メールの予兆のあとに読む）
    try:
        r = subprocess.run(
            [
                exe,
                str(REPO / "scripts" / "jarvis_property_occupancy_monthly.py"),
                "--push",
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=300,
        )
        print(r.stderr or "", file=sys.stderr, end="")
        print(r.stdout or "", file=sys.stderr, end="")
    except Exception as e:
        print(f"# occupancy monthly (118) failed: {e}", file=sys.stderr)
    return cards_n, fin_n, sub_n, occ_n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--triage-only", action="store_true")
    ap.add_argument("--watch-only", action="store_true")
    ap.add_argument("--full", action="store_true", help="lanes/finance/subscriptions も含めて push")
    args = ap.parse_args(argv)

    sb = client()
    t = w = digest = oc_digest = oc_health = 0
    if not args.watch_only:
        t = push_triage(sb)
        digest = push_other_mail_digest(sb)
        oc_digest = push_openchat_digest()
    if not args.triage_only:
        w = push_watch(sb)
        # watch 後に健全性で openchat_threads を上書き（構造化 payload）
        oc_health = push_openchat_thread_health()
    cards = finance = subscriptions = occupancy = 0
    if args.full or (not args.triage_only and not args.watch_only):
        cards, finance, subscriptions, occupancy = push_lanes_finance_subscriptions()
    print(
        json.dumps(
            {
                "triage": t,
                "watch": w,
                "other_mail_digest": digest,
                "openchat_digest": oc_digest,
                "openchat_thread_health": oc_health,
                "lanes": cards,
                "finance": finance,
                "subscriptions": subscriptions,
                "occupancy_mail": occupancy,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
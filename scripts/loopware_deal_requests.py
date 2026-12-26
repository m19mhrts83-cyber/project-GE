#!/usr/bin/env python3
"""ループウェア（Nody /deals）の物件判断ボタンで積んだ依頼を拾う（アイテム307・2026-12-06）。

依頼の置き場: Supabase public.loopware_deal_requests
  kind=inquiry_draft … 問い合わせ（資料請求）メールの下書き。AI を呼ばない（既存テンプレ build_preview）。送信しない
  kind=deep_research … 内見に行くか判断する詳しい調査。AI の担当（117／Orca の工兵）が claim → 調べる → complete

使い方（Mac。env は launchd ラッパーと同じく JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY）:
  python scripts/loopware_deal_requests.py list [--kind deep_research] [--status requested]
  python scripts/loopware_deal_requests.py draft-inquiry [--limit 5] [--dry-run]     # 下書きを作って結果に入れる
  python scripts/loopware_deal_requests.py claim --kind deep_research --by orca-claude  # 1件取る（JSON を出す）
  python scripts/loopware_deal_requests.py complete --id <uuid> --result-file out.json  # 結果を戻す
  python scripts/loopware_deal_requests.py fail --id <uuid> --error "理由"

調査結果の形（complete の JSON）:
  {"verdict": "go_view|pass|unsure", "summary": "…", "points": ["…"], "sources": ["https://…"],
   "researched_by": "117", "basis_date": "YYYY-MM-DD"}
送信・削除・課金はしない。結果は同じ物件の画面（/deals）に出る。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

TABLE = "loopware_deal_requests"
KINDS = ("inquiry_draft", "deep_research")
VERDICTS = ("go_view", "pass", "unsure")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


# ---------------------------------------------------------------- 純粋な部品（テスト対象）

def draft_result(preview: dict[str, Any]) -> dict[str, Any]:
    """build_preview の戻りから、画面に出す下書きだけを取り出す（送信はしない印つき）。"""
    channel = str(preview.get("inquiry_channel") or "")
    out = {
        "to": str(preview.get("to") or ""),
        "subject": str(preview.get("subject") or ""),
        "body": str(preview.get("body") or ""),
        "inquiry_channel": channel,
        "channel_reason": str(preview.get("channel_reason") or ""),
        "from_account": str(preview.get("from_account") or ""),
        "listing_url": str(preview.get("listing_url") or ""),
        "made_by": "program:build_preview",
        "sent": False,
    }
    if channel == "not_applicable":
        out["note"] = "第一問合せの対象外（調査メモ・業者開拓メモ等）。下書きは参考"
    return out


def validate_research(result: Any) -> tuple[bool, str]:
    """調査結果の形を確かめる。verdict と summary は必須。根拠（sources）は1つ以上。"""
    if not isinstance(result, dict):
        return False, "result は JSON のオブジェクト"
    if result.get("verdict") not in VERDICTS:
        return False, f"verdict は {'/'.join(VERDICTS)} のどれか"
    if not str(result.get("summary") or "").strip():
        return False, "summary が空"
    src = result.get("sources")
    if not isinstance(src, list) or not [s for s in src if str(s).strip()]:
        return False, "sources（調べた所）が1つ以上必要"
    pts = result.get("points")
    if pts is not None and not isinstance(pts, list):
        return False, "points は配列"
    return True, ""


def research_brief(req: dict[str, Any], deal: dict[str, Any]) -> dict[str, Any]:
    """claim した調査依頼を、AI の担当へ渡す形にする（物件の材料と、戻す形）。"""
    sj = deal.get("summary_json") if isinstance(deal.get("summary_json"), dict) else {}
    return {
        "request_id": req.get("id"),
        "deal_id": deal.get("id") or req.get("deal_id"),
        "kind": req.get("kind"),
        "note": req.get("note"),
        "deal": {
            "title": deal.get("title"),
            "area": deal.get("area"),
            "structure": deal.get("structure"),
            "price_man": deal.get("price_man"),
            "yield_pct": deal.get("yield_pct"),
            "match_score": deal.get("match_score"),
            "summary_json": sj,
        },
        "ask": (
            "内見に行くべきか判断できる材料を、公開情報だけで集める（ログイン・問合せ・資料請求はしない）。"
            "土地値・再建築・ハザード・賃料相場（ペルソナ）・修繕の見込み・融資の付きやすさ・神大家の過去事例との比較。"
            "金額・日付は出どころと基準日を添え、確かめられない物は『未確認』と書く。"
        ),
        "return_format": {
            "verdict": "go_view|pass|unsure",
            "summary": "3行以内の結論",
            "points": ["内見で確かめる所・交渉の所"],
            "sources": ["調べたURL・資料"],
            "researched_by": "担当名",
            "basis_date": "YYYY-MM-DD",
        },
        "complete_cmd": f"python scripts/loopware_deal_requests.py complete --id {req.get('id')} --result-file <結果.json>",
    }


# ---------------------------------------------------------------- Supabase

def fetch_deal(sb: Any, deal_id: str) -> dict[str, Any] | None:
    r = sb.table("kurashift_re_deals").select("*").eq("id", deal_id).limit(1).execute()
    rows = r.data or []
    return rows[0] if rows else None


def list_requests(sb: Any, *, kind: str | None, status: str | None, limit: int = 50) -> list[dict[str, Any]]:
    q = sb.table(TABLE).select("id, deal_id, kind, status, requested_by, claimed_by, attempts, created_at, finished_at, error_text")
    if kind:
        q = q.eq("kind", kind)
    if status:
        q = q.eq("status", status)
    return q.order("created_at").limit(limit).execute().data or []


def claim(sb: Any, kind: str, by: str, *, limit: int = 1) -> list[dict[str, Any]]:
    """requested → in_progress。同時に2者が取らないよう、status=requested を条件に更新して取れた物だけ返す。"""
    rows = list_requests(sb, kind=kind, status="requested", limit=limit * 3)
    got: list[dict[str, Any]] = []
    for row in rows:
        if len(got) >= limit:
            break
        r = (
            sb.table(TABLE)
            .update({
                "status": "in_progress",
                "claimed_by": by[:60],
                "claimed_at": now_iso(),
                "updated_at": now_iso(),
                "attempts": int(row.get("attempts") or 0) + 1,
            })
            .eq("id", row["id"])
            .eq("status", "requested")
            .execute()
        )
        if r.data:
            got.append({**row, **r.data[0]})
            if kind == "deep_research":
                try:  # 段階（依頼デッキ）: 詳しい調査を始めた。失敗しても claim を止めない
                    from jarvis_deal_stage import safe_set_stage

                    safe_set_stage(row.get("deal_id"), "researching", actor=f"loopware:{by[:40]}",
                                   run_id=str(row["id"]), only_if_null_or_before=True)
                except Exception as e:  # noqa: BLE001
                    print(f"# deal_stage import/書き込み失敗: {type(e).__name__}", file=sys.stderr)
    return got


def finish(sb: Any, req_id: str, *, result: dict[str, Any] | None = None, error: str | None = None) -> None:
    fields: dict[str, Any] = {"finished_at": now_iso(), "updated_at": now_iso()}
    if error is None:
        fields.update({"status": "done", "result": result or {}, "error_text": None})
    else:
        fields.update({"status": "failed", "error_text": error[:500]})
    sb.table(TABLE).update(fields).eq("id", req_id).eq("status", "in_progress").execute()


def draft_inquiries(sb: Any, *, limit: int, dry_run: bool) -> dict[str, int]:
    """下書きの依頼を既存テンプレ（AI なし）で作り、結果に入れる。送信はしない。"""
    from jarvis_kurashift_re_inquiry import build_preview

    counts = {"done": 0, "failed": 0, "seen": 0}
    if dry_run:
        rows = list_requests(sb, kind="inquiry_draft", status="requested", limit=limit)
    else:
        rows = claim(sb, "inquiry_draft", "script:draft-inquiry", limit=limit)
    for req in rows:
        counts["seen"] += 1
        deal = fetch_deal(sb, str(req["deal_id"]))
        if not deal:
            if not dry_run:
                finish(sb, req["id"], error="物件が見つからない")
            counts["failed"] += 1
            continue
        try:
            res = draft_result(build_preview(deal))
        except Exception as e:  # noqa: BLE001 — 1件の失敗で他を止めない
            if not dry_run:
                finish(sb, req["id"], error=f"下書きを作れなかった: {e}")
            counts["failed"] += 1
            continue
        if dry_run:
            print(json.dumps({"request_id": req["id"], "subject": res["subject"], "channel": res["inquiry_channel"]}, ensure_ascii=False))
        else:
            finish(sb, req["id"], result=res)
        counts["done"] += 1
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--kind", choices=KINDS)
    p.add_argument("--status", default="requested")
    p = sub.add_parser("draft-inquiry")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("claim")
    p.add_argument("--kind", choices=KINDS, required=True)
    p.add_argument("--by", required=True)
    p.add_argument("--limit", type=int, default=1)
    p = sub.add_parser("complete")
    p.add_argument("--id", required=True)
    p.add_argument("--result-file", required=True)
    p = sub.add_parser("fail")
    p.add_argument("--id", required=True)
    p.add_argument("--error", required=True)
    a = ap.parse_args()

    sb = sb_client()
    if a.cmd == "list":
        print(json.dumps(list_requests(sb, kind=a.kind, status=a.status or None), ensure_ascii=False, indent=1))
    elif a.cmd == "draft-inquiry":
        print(json.dumps(draft_inquiries(sb, limit=a.limit, dry_run=a.dry_run), ensure_ascii=False))
    elif a.cmd == "claim":
        out = []
        for req in claim(sb, a.kind, a.by, limit=a.limit):
            deal = fetch_deal(sb, str(req["deal_id"])) or {}
            out.append(research_brief(req, deal) if a.kind == "deep_research" else {"request_id": req["id"], "deal_id": req["deal_id"]})
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    elif a.cmd == "complete":
        res = json.loads(Path(a.result_file).read_text(encoding="utf-8"))
        row = (sb.table(TABLE).select("kind, status").eq("id", a.id).limit(1).execute().data or [None])[0]
        if not row:
            raise SystemExit("依頼が見つかりません")
        if row["status"] != "in_progress":
            raise SystemExit(f"in_progress ではありません（{row['status']}）。先に claim する")
        if row["kind"] == "deep_research":
            ok, why = validate_research(res)
            if not ok:
                raise SystemExit(f"結果の形が違います: {why}")
        finish(sb, a.id, result=res)
        print(json.dumps({"ok": True, "id": a.id}))
    elif a.cmd == "fail":
        finish(sb, a.id, error=a.error)
        print(json.dumps({"ok": True, "id": a.id, "status": "failed"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""オプチャ: md（正の控え）→ DB → 公開状態 → AI ナビから引ける状態 の突き合わせ（2026-12-08 追加）。

毎日の回（launchd/openchat_md_db_sync_runner.sh）で、取込と公開のあとに呼ぶ。常時監視を止めている間に
走るので、md は取込の時と同じ中身で比べられる。夜の点検（scripts/jarvis_night_precheck_openchat.py の N9）が
結果の状態ファイルを読み、抜け・滞留・未実行で AI を起こす。

  - md の読み方と id の作り方は取込（jarvis_kurashift_openchat_sync.parse_routes）と同じ
  - DB は読むだけ（id・公開状態・作成時刻・埋め込みの有無。本文と埋め込みの値は読まない）
  - AI ナビ（kamiooya-qa の Edge Function semantic-search）が読む条件:
      キーワード検索・一覧・スレッド表示 … ingest_status = 'ready'
      意味検索（match_openchat_semantic） … ingest_status = 'ready' かつ embedding が入っている
    埋め込みは GHA（westudy-raimo-weekly.yml の embed_to_supabase.py・毎日 8:00 JST 目安）が付ける
  - 状態ファイルは件数だけ。部屋名・人名・本文・id は残さない
  - 追加の AI API は使わない。DB への書き込みはしない

  python3 scripts/jarvis_openchat_reconcile.py               # 突き合わせて表示だけ
  python3 scripts/jarvis_openchat_reconcile.py --write-health  # 毎日の回: 状態ファイルにも残す

終了コード: 0=突き合わせできた（抜けがあっても 0。判定は夜の点検） / 1=読めなかった（状態ファイルに failed）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

# ==== 【差し替え】突き合わせの設定はここだけ（夜の点検 N9 もここを読む） ====
HOME = Path.home()
OPS_STATE = HOME / ".local" / "share" / "jarvis" / "openchat-ops"
RECONCILE_HEALTH = OPS_STATE / "openchat_reconcile_health.json"
TABLE = "line_openchat_logs"  # kamiooya-qa（接続先は scripts/kamiooya_target.py）
MD_SOURCE_SYSTEM = "line_openchat"  # md 由来の行（添付は line_openchat_attachment で md に無い）
EMBED_GRACE_HOURS = 48  # 行ができてから埋め込みを待つ時間（GHA は毎日1回・数時間遅れることがある）
NIGHT_YELLOW_HOURS = 14  # 突き合わせの最終実行からこれ以上 → 黄（1回抜け）
NIGHT_RED_HOURS = 36  # 〃 → 赤（7:40 と 20:30 が2回続けて未実行）
MISSING_RED_MIN = 1  # md にあって DB に無い id がこれ以上 → 赤
STAGING_RED_MIN = 1  # staging のまま（公開の段が動いていない）がこれ以上 → 赤
EMBED_STALE_RED_MIN = 1  # 公開済みで EMBED_GRACE_HOURS を過ぎても埋め込みが無い行がこれ以上 → 赤
# ==== 差し替えここまで ====

JST = timezone(timedelta(hours=9))


def _parse_ts(v: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def reconcile(
    md_entries: Iterable[dict[str, Any]],
    db_rows: Iterable[dict[str, Any]],
    no_embedding_ids: set[str],
    now: datetime,
    *,
    missing_md: int = 0,
) -> dict[str, int]:
    """件数だけを返す（純粋関数）。

    md_entries: parse_routes の戻り（id・content）。db_rows: id・ingest_status・source_system・created_at。
    no_embedding_ids: ready のうち embedding が空の id。
    """
    contents: dict[str, set[str]] = {}
    md_entries_n = 0
    for e in md_entries:
        rid = str(e.get("id") or "")
        if not rid:
            continue
        md_entries_n += 1
        contents.setdefault(rid, set()).add(str(e.get("content") or ""))
    md_ids = set(contents)
    # 同じ id になる重複ブロック（取込は後勝ちで1行にまとめる。抜けではない）
    dup_blocks = md_entries_n - len(md_ids)
    dup_variant_ids = sum(1 for v in contents.values() if len(v) > 1)

    db: dict[str, dict[str, Any]] = {}
    for r in db_rows:
        rid = str(r.get("id") or "")
        if rid:
            db[rid] = r
    grace = now - timedelta(hours=EMBED_GRACE_HOURS)

    status: dict[str, int] = {"ready": 0, "excluded": 0, "staging": 0, "other": 0}
    ready_no_emb = ready_no_emb_stale = 0
    for rid in md_ids & set(db):
        st = str(db[rid].get("ingest_status") or "")
        status[st if st in status else "other"] += 1
        if st == "ready" and rid in no_embedding_ids:
            ready_no_emb += 1
            created = _parse_ts(db[rid].get("created_at"))
            if created is None or created < grace:
                ready_no_emb_stale += 1

    db_md_rows = [r for r in db.values() if str(r.get("source_system") or "") == MD_SOURCE_SYSTEM]
    return {
        "md_routes_missing": int(missing_md),
        "md_entries": md_entries_n,
        "md_ids": len(md_ids),
        "md_dup_blocks": dup_blocks,
        "md_dup_variant_ids": dup_variant_ids,
        "db_rows": len(db),
        "db_md_rows": len(db_md_rows),
        "db_other_rows": len(db) - len(db_md_rows),
        "db_md_rows_not_in_md": sum(1 for r in db_md_rows if str(r.get("id")) not in md_ids),
        "missing_in_db": len(md_ids - set(db)),
        "md_ready": status["ready"],
        "md_excluded": status["excluded"],
        "md_staging": status["staging"],
        "md_other_status": status["other"],
        "staging_all": sum(1 for r in db.values() if str(r.get("ingest_status") or "") == "staging"),
        "searchable_semantic": status["ready"] - ready_no_emb,
        "ready_no_embedding": ready_no_emb,
        "ready_no_embedding_stale": ready_no_emb_stale,
    }


def summary_line(counts: dict[str, int]) -> str:
    c = counts
    return (
        f"オプチャ突き合わせ: md {c['md_ids']}件（重複ブロック{c['md_dup_blocks']}）→ DB 未取込{c['missing_in_db']}"
        f" / 公開{c['md_ready']}・除外{c['md_excluded']}・staging{c['staging_all']}"
        f" / 意味検索可{c['searchable_semantic']}・埋め込み待ち{c['ready_no_embedding']}"
        f"（{EMBED_GRACE_HOURS}時間超{c['ready_no_embedding_stale']}）"
    )


# ---- 読み取り（DB は読むだけ） ----


def _paged(make_query, page: int = 1000) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        chunk = list(make_query().order("id").range(offset, offset + page - 1).execute().data or [])
        out.extend(chunk)
        if len(chunk) < page:
            return out
        offset += page


def fetch_db(sb: Any) -> tuple[list[dict[str, Any]], set[str]]:
    rows = _paged(lambda: sb.table(TABLE).select("id,ingest_status,source_system,created_at"))
    no_emb = _paged(
        lambda: sb.table(TABLE).select("id").eq("ingest_status", "ready").is_("embedding", "null")
    )
    return rows, {str(r.get("id")) for r in no_emb if r.get("id")}


def write_health(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def run(now: datetime | None = None, routes_yaml: Path | None = None) -> dict[str, Any]:
    # 取込と同じ読み方にするため、取込スクリプトの関数を使う（重い import はここで）
    import jarvis_kurashift_openchat_sync as sync

    now = now or datetime.now(JST)
    entries, missing_md = sync.parse_routes(sync.load_routes(routes_yaml or sync.ROUTES_YAML))
    for p in sync.QA_ENV_CANDIDATES:
        sync.load_dotenv_file(p)
    rows, no_emb = fetch_db(sync.qa_sb())
    counts = reconcile(entries, rows, no_emb, now, missing_md=missing_md)
    gaps = (
        counts["missing_in_db"] >= MISSING_RED_MIN
        or counts["staging_all"] >= STAGING_RED_MIN
        or counts["ready_no_embedding_stale"] >= EMBED_STALE_RED_MIN
        or counts["md_routes_missing"] > 0
    )
    return {"at": now.isoformat(), "state": "gaps" if gaps else "ok", "counts": counts}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write-health", action="store_true", help=f"結果を {RECONCILE_HEALTH} に残す")
    ap.add_argument("--routes-yaml", type=Path, help="部屋の一覧（既定は取込と同じ line_unofficial_poc/open_chat_routes.yaml）")
    args = ap.parse_args(argv)
    try:
        result = run(routes_yaml=args.routes_yaml)
    except Exception as exc:  # noqa: BLE001 — 読めなかった事実を残す（0件と扱わない）
        result = {"at": datetime.now(JST).isoformat(), "state": "failed", "reason": type(exc).__name__}
        print(f"⚠️ オプチャ突き合わせ: 読めなかった（{type(exc).__name__}）")
        if args.write_health:
            write_health(RECONCILE_HEALTH, result)
        return 1
    print(summary_line(result["counts"]) + f" state={result['state']}")
    if args.write_health:
        write_health(RECONCILE_HEALTH, result)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())

#!/usr/bin/env python3
"""業者開拓（S2 地場業者 re）・管理会社開拓（S9 mgmt）台帳の Supabase 正本アクセス（段階2・2026-12-02）。

台帳モジュール（jarvis_kurashift_vendor_list / jarvis_kurashift_mgmt_vendor_list）の
load_list / save_list がここを呼ぶ。既存の道具は load_list / save_list の形のまま使える。

切替（明示の opt-in）:
  JARVIS_VENDOR_LEDGER_BACKEND=supabase  … Supabase の業者表を読む・書く（YAML は読まない）
  未設定 / yaml                          … 従来どおり config/*.yaml
  （テストは LIST_PATH を一時ファイルに差し替えるので、その時は常に YAML）

形:
  load(kind) -> {"settings": {...}, "vendors": [ {...YAML と同じ形...} ]}
  save(kind, data) -> 読んだ時からの差分だけ書く（変わった社だけ・消えた社は消さない）
    - 列に無いキー（nurture_last_sent_at 等）は ledger_extra(jsonb) に入る
    - settings は kurashift_vendor_list_settings に入る
"""
from __future__ import annotations

import copy
import json
import os
import sys
from datetime import date, datetime, timezone
from typing import Any, Callable

KINDS = ("re", "mgmt")
VENDOR_TABLES = {"re": "kurashift_re_vendors", "mgmt": "kurashift_re_mgmt_vendors"}
SETTINGS_TABLE = "kurashift_vendor_list_settings"
BACKEND_ENV = "JARVIS_VENDOR_LEDGER_BACKEND"

# YAML では空文字だった列（None → "" で返し、既存の str(...).strip() 系を壊さない）
_KEEP_NONE = frozenset(
    {"vacancy_listing_ok", "priority", "list_no", "alive_due_days", "services", "ledger_extra"}
)
_DB_ONLY = frozenset({"synced_at", "ledger_extra"})

# 読んだ時の行（差分書き込み用）。key=id(data)
_SNAPSHOTS: dict[int, dict[str, dict[str, Any]]] = {}
_SETTINGS_SNAP: dict[int, Any] = {}

_client: Any = None


def db_enabled() -> bool:
    return (os.environ.get(BACKEND_ENV) or "").strip().lower() == "supabase"


def client() -> Any:
    global _client
    if _client is None:
        url = os.environ.get("JARVIS_SUPABASE_URL")
        key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
        if not url or not key:
            raise SystemExit(
                f"{BACKEND_ENV}=supabase には JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です"
            )
        from supabase import create_client

        _client = create_client(url, key)
    return _client


def set_client(c: Any) -> None:
    """テスト用（偽クライアント）。"""
    global _client
    _client = c


def row_builder(kind: str) -> Callable[..., dict[str, Any]]:
    if kind == "re":
        from jarvis_kurashift_vendor_sync import vendor_row
    else:
        from jarvis_kurashift_mgmt_vendor_sync import vendor_row
    return vendor_row


def _json_safe(v: Any) -> Any:
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_safe(x) for x in v]
    return v


def to_db_row(kind: str, v: dict[str, Any], *, stamp: str) -> dict[str, Any]:
    """YAML 形の 1 社 → 表の 1 行（sync と同じ投影）。比較のため synced_at/updated_at は stamp 固定。"""
    row = row_builder(kind)(copy.deepcopy(v), synced_at=stamp)
    row.pop("synced_at", None)
    return _json_safe(row)


def from_db_row(row: dict[str, Any]) -> dict[str, Any]:
    v: dict[str, Any] = {}
    for k, val in row.items():
        if k in _DB_ONLY:
            continue
        if val is None and k not in _KEEP_NONE:
            val = ""
        v[k] = val
    extra = row.get("ledger_extra")
    if isinstance(extra, dict):
        for k, val in extra.items():
            v.setdefault(k, val)
    return v


def _fetch_all(table: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    page = 1000
    start = 0
    while True:
        res = client().table(table).select("*").order("id").range(start, start + page - 1).execute()
        rows = list(res.data or [])
        out.extend(rows)
        if len(rows) < page:
            return out
        start += page


def load(kind: str) -> dict[str, Any]:
    rows = _fetch_all(VENDOR_TABLES[kind])
    st = client().table(SETTINGS_TABLE).select("settings").eq("list", kind).limit(1).execute().data or []
    settings = dict((st[0] or {}).get("settings") or {}) if st else {}
    vendors = [from_db_row(r) for r in rows]
    data = {"settings": settings, "vendors": vendors}
    stamp = "1970-01-01T00:00:00+00:00"
    _SNAPSHOTS[id(data)] = {
        str(v["id"]): to_db_row(kind, v, stamp=stamp) for v in vendors if v.get("id")
    }
    _SETTINGS_SNAP[id(data)] = copy.deepcopy(settings)
    return data


def diff_rows(
    kind: str, data: dict[str, Any], snapshot: dict[str, dict[str, Any]] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """(新しい社の全行, 既存社の変わった列だけ, 消えた id)。"""
    stamp = "1970-01-01T00:00:00+00:00"
    inserts: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for v in data.get("vendors") or []:
        if not isinstance(v, dict) or not v.get("id"):
            continue
        vid = str(v["id"])
        seen.add(vid)
        row = to_db_row(kind, v, stamp=stamp)
        prev = (snapshot or {}).get(vid)
        if prev is None:
            inserts.append(row)
            continue
        changed = {k: val for k, val in row.items() if k != "updated_at" and prev.get(k) != val}
        if changed:
            changed["id"] = vid
            updates.append(changed)
    missing = sorted(set(snapshot or {}) - seen)
    return inserts, updates, missing


def save(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    snapshot = _SNAPSHOTS.get(id(data))
    if snapshot is None:
        # load() を通っていない data（取込の作り直し等）: 表の今の行と比べる
        cur = load(kind)
        snapshot = _SNAPSHOTS.pop(id(cur))
        _SETTINGS_SNAP[id(data)] = _SETTINGS_SNAP.pop(id(cur))
    inserts, updates, missing = diff_rows(kind, data, snapshot)
    for i in range(0, len(inserts), 50):
        batch = [{**r, "updated_at": now, "synced_at": now} for r in inserts[i : i + 50]]
        client().table(VENDOR_TABLES[kind]).upsert(batch, on_conflict="id").execute()
    for u in updates:
        vid = u.pop("id")
        client().table(VENDOR_TABLES[kind]).update({**u, "updated_at": now}).eq("id", vid).execute()
    settings = data.get("settings") or {}
    if _json_safe(settings) != _json_safe(_SETTINGS_SNAP.get(id(data)) or {}):
        client().table(SETTINGS_TABLE).upsert(
            {"list": kind, "settings": _json_safe(settings), "updated_at": now}, on_conflict="list"
        ).execute()
    # 次の save に備えて snapshot を今の状態へ
    stamp = "1970-01-01T00:00:00+00:00"
    _SNAPSHOTS[id(data)] = {
        str(v["id"]): to_db_row(kind, v, stamp=stamp)
        for v in (data.get("vendors") or [])
        if isinstance(v, dict) and v.get("id")
    }
    for vid in missing:
        _SNAPSHOTS[id(data)].setdefault(vid, snapshot[vid])
    _SETTINGS_SNAP[id(data)] = copy.deepcopy(settings)
    if missing:
        print(
            f"# vendor_ledger({kind}): 台帳から外れた {len(missing)} 社は表から消さない（段階2の方針）",
            file=sys.stderr,
        )
    return {"inserted": len(inserts), "updated": len(updates), "kept_missing": len(missing)}


def summary_counts(vendors: list[dict[str, Any]]) -> dict[str, Any]:
    by: dict[str, int] = {}
    for v in vendors:
        st = str(v.get("status") or "")
        by[st] = by.get(st, 0) + 1
    return {"total": len(vendors), "by_status": dict(sorted(by.items()))}


if __name__ == "__main__":
    # 件数と状態の集計だけ（値は出さない）
    for k in KINDS:
        d = load(k)
        print(k, json.dumps(summary_counts(d["vendors"]), ensure_ascii=False))

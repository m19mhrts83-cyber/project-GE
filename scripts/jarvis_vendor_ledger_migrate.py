#!/usr/bin/env python3
"""段階2の移し替え: YAML 台帳（re / mgmt）→ Supabase 業者表・設定表（足す・上書きだけ。消さない）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  # 比べるだけ（件数・状態の集計・列ごとの不一致件数。値は出さない）
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_ledger_migrate.py --check
  # 移す（YAML の全列・全文の notes・列に無いキーは ledger_extra・settings）→ そのあと --check
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_ledger_migrate.py --apply

既存の YAML→表 sync は notes を 1000 字・last_result を 500 字で切っていた。--apply で全文に戻す。
表にだけある社（YAML に無い id）は消さず、件数として出す。

元に戻す（YAML 正本へ）時は、先に表 → YAML を書き戻す（切替後の変更は表にだけあるため）:
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_ledger_migrate.py --export-yaml
  # 書き戻した YAML と表が一致するか（--check が 0 で終われば一致）→ そのあと env とリポ変数を消す
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_mgmt_vendor_list as mgmt_list  # noqa: E402
import jarvis_kurashift_vendor_list as re_list  # noqa: E402
import jarvis_vendor_ledger_store as store  # noqa: E402

MODS = {"re": re_list, "mgmt": mgmt_list}
STAMP = "1970-01-01T00:00:00+00:00"
IGNORE = frozenset({"synced_at", "updated_at"})


def yaml_data(kind: str) -> dict[str, Any]:
    mod = MODS[kind]
    p = Path(mod._DEFAULT_LIST_PATH)
    if not p.is_file():
        raise SystemExit(f"YAML がありません: {p.name}")
    return mod.load_list(p)  # path 指定なので必ず YAML


def compare(kind: str) -> dict[str, Any]:
    y = yaml_data(kind)
    yv = [v for v in (y.get("vendors") or []) if isinstance(v, dict) and v.get("id")]
    rows = store._fetch_all(store.VENDOR_TABLES[kind])
    by_db = {str(r["id"]): r for r in rows}
    col_mismatch: dict[str, int] = {}
    missing_in_db: list[str] = []
    for v in yv:
        want = store.to_db_row(kind, v, stamp=STAMP)
        got = by_db.get(str(v["id"]))
        if got is None:
            missing_in_db.append(str(v["id"]))
            continue
        for k, val in want.items():
            if k in IGNORE:
                continue
            g = got.get(k)
            if k == "ledger_extra":
                g = g or {}
            if g != val:
                col_mismatch[k] = col_mismatch.get(k, 0) + 1
    db_only = sorted(set(by_db) - {str(v["id"]) for v in yv})
    st = client_settings(kind)
    return {
        "yaml": store.summary_counts(yv),
        "db": store.summary_counts([store.from_db_row(r) for r in rows]),
        "missing_in_db": len(missing_in_db),
        "db_only_ids": len(db_only),
        "column_mismatch": dict(sorted(col_mismatch.items())),
        "settings_match": store._json_safe(y.get("settings") or {}) == st,
    }


def client_settings(kind: str) -> dict[str, Any]:
    res = store.client().table(store.SETTINGS_TABLE).select("settings").eq("list", kind).limit(1).execute()
    data = res.data or []
    return dict((data[0] or {}).get("settings") or {}) if data else {}


def ok(result: dict[str, Any]) -> bool:
    """YAML の社が全部・全列で表と一致し、設定も一致。件数・状態の集計も一致
    （表にだけある社がある時は件数が合わないので、その数を別に出す）。"""
    same_counts = result["yaml"] == result["db"] or result["db_only_ids"] > 0
    return (
        same_counts
        and result["missing_in_db"] == 0
        and not result["column_mismatch"]
        and result["settings_match"]
    )


def apply(kind: str) -> dict[str, Any]:
    y = yaml_data(kind)
    yv = [v for v in (y.get("vendors") or []) if isinstance(v, dict) and v.get("id")]
    now = datetime.now(timezone.utc).isoformat()
    rows = []
    for v in yv:
        r = store.to_db_row(kind, v, stamp=now)
        r["synced_at"] = now
        rows.append(r)
    for i in range(0, len(rows), 50):
        store.client().table(store.VENDOR_TABLES[kind]).upsert(rows[i : i + 50], on_conflict="id").execute()
    store.client().table(store.SETTINGS_TABLE).upsert(
        {"list": kind, "settings": store._json_safe(y.get("settings") or {}), "updated_at": now},
        on_conflict="list",
    ).execute()
    return {"upserted": len(rows)}


def export_yaml(kind: str) -> dict[str, Any]:
    """表 → YAML（元に戻す用）。既存 YAML は *.before-export-YYYYMMDDHHMM に退避してから書く。"""
    mod = MODS[kind]
    data = store.load(kind)
    data.pop("_db", None)
    p = Path(mod._DEFAULT_LIST_PATH)
    kept = ""
    if p.is_file():
        bak = p.with_name(p.name + ".before-export-" + datetime.now().strftime("%Y%m%d%H%M"))
        p.replace(bak)
        kept = bak.name
    vendors = []
    for v in data.get("vendors") or []:
        v = {k: val for k, val in v.items() if k != "ledger_extra"}
        vendors.append(v)
    mod.save_list({"settings": data.get("settings") or {}, "vendors": vendors}, p)
    return {"written": p.name, "vendors": len(vendors), "previous_kept_as": kept}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--kind", choices=["re", "mgmt", "all"], default="all")
    ap.add_argument("--export-yaml", action="store_true", help="表 → YAML（元に戻す用）")
    args = ap.parse_args()
    kinds = ["re", "mgmt"] if args.kind == "all" else [args.kind]
    if args.export_yaml:
        res = {k: export_yaml(k) for k in kinds}
        res.update({f"{k}_check": compare(k) for k in kinds})
        good = all(ok(res[f"{k}_check"]) for k in kinds)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if good else 1
    out: dict[str, Any] = {}
    all_ok = True
    for k in kinds:
        entry: dict[str, Any] = {}
        if args.apply:
            entry["before"] = compare(k)
            entry["apply"] = apply(k)
        entry["after" if args.apply else "check"] = res = compare(k)
        entry["ok"] = ok(res)
        all_ok = all_ok and entry["ok"]
        out[k] = entry
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

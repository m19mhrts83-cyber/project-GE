#!/usr/bin/env python3
"""番号の付いた物件に、メールから取れた「値段の点」を観測の表へ書き足す（AI は呼ばない・ミッション013・アイテム861）。

何をする物か:
  物件の正本（re_properties）で番号がある物件につながっている取引の行（re_property_deal_links）を読む。
  メール1便ごとに、re_property_observations へ値段の点（point_only）を1行足す。画面は v_re_property_price_points で読む。

決まり（price_history_v2・2027-01-03 了承）:
  - 同じ配信（R0：同じ gmail_id か、同じ題名・同じ差出の写しが10分以内に届いた物）は観測1回。出典は sources に全部残す
  - 別の便は、その便の日時と、その便の行の値段で1行。元の行の値は使い回さない。値段が読めない便は理由を書いて値段を空にする
  - 確かめ済み（listing_confirmed）は、同じ物件の前の点と、掲載の番号（サイトの募集の番号）が完全に一致した時だけ。
    それ以外は「まだ確かめていない」のまま。値段・神大家の No. などの候補の鍵（candidate_key）では付けない
  - 物件をまたいではつながない（「関係あり」の組も、別々の物件のまま）
  - 遅れて届いた写しは、前の行を書き換えず、出典を足した新しい行で置き換える（supersedes_obs_id・同じ種類の行どうし）
  - 行は消さない。外す時は束（write_batch）ごとに取り消しの印（re_property_price_void_batch）を付ける

使い方（service_role の鍵が要る）:
  python scripts/jarvis_re_property_price_points.py --dry-run                       # 既定。数だけを出す（書かない）
  python scripts/jarvis_re_property_price_points.py --apply --test --batch price-B0 # 試しの印（is_test）で書く
  python scripts/jarvis_re_property_price_points.py --apply --real --batch price-B1 # 本物を書く
  GHA では repo 変数 RE_PRICE_POINTS_MODE（test / real）を付けた時だけ書く。付けなければ dry-run だけ。
  出力は数だけ（物件名・地名・金額は出さない。Actions のログは公開のため）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from typing import Any

SITES = ("suumo", "homes", "kenbiya", "rakumachi", "athome")
PORTAL_PATTERNS = (
    ("homes", r"homes\.co\.jp/bukkendetail/index/(\d+)"),
    ("kenbiya", r"kenbiya\.com/.*?/re_(\w+)"),
    ("rakumachi", r"rakumachi\.jp/.*?/(\d{5,})"),
    ("suumo", r"suumo\.jp/.*?/nc_(\d+)"),
    ("athome", r"athome\.co\.jp/.*?/(\d{6,})"),
)
LISTING_KEY_RE = re.compile(r"^(suumo|homes|kenbiya|rakumachi|athome):[0-9A-Za-z_]+$")   # 表の決まりと同じ形
TWIN_MINUTES = 10


def norm(s: Any) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    return re.sub(r"[\s・,、。()（）\[\]【】「」/／\-－ー〜~]", "", s)


def sj_of(d: dict[str, Any]) -> dict[str, Any]:
    v = d.get("summary_json")
    return v if isinstance(v, dict) else {}


def deal_urls(d: dict[str, Any]) -> list[str]:
    s = sj_of(d)
    g = s.get("grok") if isinstance(s.get("grok"), dict) else {}
    out = [str(x) for x in (g.get("url"), s.get("listing_url"), s.get("inquiry_url"), s.get("listing_web_url"), g.get("inquiry_url")) if x]
    fp = d.get("property_fingerprint") or ""
    if fp.startswith("url:"):
        out.append(fp[4:])
    return out


def portal_listing_id(url: str) -> str | None:
    """サイトの募集の番号（例 homes:123）。番号が取れない URL は None（共通の窓口・検索の頁など）。"""
    u = unicodedata.normalize("NFKC", url)
    u = re.sub(r"^https?://www\.google\.com/url\?q=", "", u).split("&source=")[0]
    for site, pat in PORTAL_PATTERNS:
        m = re.search(pat, u)
        if m:
            return f"{site}:{m.group(1)}"
    m = re.search(r"rakumachi\.jp/.*base_property_id=(\d+)", u)
    if m:
        return f"rakumachi:{m.group(1)}"
    return None


def listing_key_of(d: dict[str, Any]) -> str | None:
    keys = sorted({k for u in deal_urls(d) for k in [portal_listing_id(u)] if k and LISTING_KEY_RE.match(k)})
    return keys[0] if len(keys) == 1 else None   # 2つ以上の番号が混ざる行は、どれとも決めない


def candidate_key_of(d: dict[str, Any]) -> str | None:
    """候補を探すだけの鍵（神大家の地域・No.・題名の残り）。推移にはつながない。"""
    t = d.get("title") or ""
    m = re.search(r"\(([^()]*?)\s*No\.?\s?(\d+)\)\s*(.*)$", t)
    if not m or "神大家" not in t:
        return None
    rest = re.sub(r"\s*\d[\d,]*万円.*$", "", m.group(3))
    return "kd:" + "|".join((norm(m.group(1)), m.group(2), norm(rest)))


def ts(s: str) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def sender_of(d: dict[str, Any]) -> str:
    return norm(sj_of(d).get("from") or "")


def gmail_ids_of(d: dict[str, Any]) -> set[str]:
    s = sj_of(d)
    ids = {str(s["gmail_id"])} if s.get("gmail_id") else set()
    if s.get("gmail_read_twin"):
        ids.add(str(s["gmail_read_twin"]))
    return ids


def same_delivery(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """R0：同じメールの写しか。同じ gmail_id、または同じ題名・同じ差出・同じ値段で10分以内。物件の一致には使わない。"""
    if gmail_ids_of(a) & gmail_ids_of(b):
        return True
    if norm(a.get("title")) != norm(b.get("title")) or sender_of(a) != sender_of(b):
        return False
    if a.get("price_man") != b.get("price_man"):   # 写しなら値段も同じ。違えば別の便として残す（値段で物件をつなぐのではない）
        return False
    return abs((ts(a["first_seen_at"]) - ts(b["first_seen_at"])).total_seconds()) <= TWIN_MINUTES * 60


def deliveries(deals: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """1つの物件の取引の行を、同じ配信ごとに束ねる（時刻の順）。"""
    groups: list[list[dict[str, Any]]] = []
    for d in sorted(deals, key=lambda x: (x["first_seen_at"], x["id"])):
        for g in groups:
            if any(same_delivery(d, x) for x in g):
                g.append(d)
                break
        else:
            groups.append([d])
    return groups


def source_of(d: dict[str, Any]) -> dict[str, Any]:
    s = sj_of(d)
    return {"gmail_id": s.get("gmail_id"), "account": d.get("source"), "deal_id": d["id"]}


def build_rows(
    props: list[dict[str, Any]],
    links: list[dict[str, Any]],
    deals: dict[str, dict[str, Any]],
    existing: list[dict[str, Any]],
    batch: str,
    test: bool,
) -> dict[str, Any]:
    """書く行を組み立てる（書かない）。existing は今ある値段の点の行（取り消していない・置き換えられていない物）。"""
    prefix = f"test:{batch}:" if test else ""
    by_prop: dict[str, list[dict[str, Any]]] = {}
    for l in links:
        d = deals.get(l["deal_id"])
        if d and d.get("first_seen_at"):
            by_prop.setdefault(l["property_id"], []).append(d)
    ex_by_key = {(e["property_id"], re.sub(r":v\d+$", "", e["obs_key"])): e for e in existing}
    rows: list[dict[str, Any]] = []
    stats = {"properties": 0, "deliveries": 0, "new": 0, "late_copy": 0, "unchanged": 0, "with_listing_no": 0,
             "confirmed": 0, "ended": 0, "no_price": 0}
    for p in props:
        pid = p["property_id"]
        groups = deliveries(by_prop.get(pid, []))
        if not groups:
            continue
        stats["properties"] += 1
        # 同じ物件で、もう見た掲載の番号（時刻つき）。今ある行と、この回の行の両方
        seen_listing: list[tuple[datetime, str]] = [(ts(e["observed_at"]), e["listing_key"]) for e in existing
                                                    if e["property_id"] == pid and e.get("listing_key")]
        has_point = any(e["property_id"] == pid for e in existing)
        for g in groups:
            stats["deliveries"] += 1
            head = g[0]
            rep = sorted(x for d in g for x in gmail_ids_of(d))
            root_key = prefix + "mail:" + (rep[0] if rep else head["id"])
            sources = [source_of(d) for d in g]
            at = ts(head["first_seen_at"])
            lk = listing_key_of(head)
            if lk:
                stats["with_listing_no"] += 1
            confirmed = bool(lk) and any(k == lk and t < at for t, k in seen_listing)
            if lk:
                seen_listing.append((at, lk))
            ended = any("受付終了" in (d.get("title") or "") for d in g)
            price = head.get("price_man")
            prev = ex_by_key.get((pid, root_key))
            if prev is not None:
                old = {json.dumps(s, sort_keys=True) for s in (prev.get("sources") or [])}
                new = [s for s in sources if json.dumps(s, sort_keys=True) not in old]
                if not new:
                    stats["unchanged"] += 1
                    continue
                n = int(m.group(1)) + 1 if (m := re.search(r":v(\d+)$", prev["obs_key"])) else 2
                row = {k: prev.get(k) for k in ("property_id", "observed_at", "researcher", "kind", "point_only", "listing_state",
                                                 "price_basis", "asking_price_jpy", "portal", "listing_key", "listing_confirmed",
                                                 "candidate_key", "unknown_reasons", "is_test")}
                row.update({"obs_key": f"{root_key}:v{n}", "sources": (prev.get("sources") or []) + new,
                            "supersedes_obs_id": prev["obs_id"], "write_batch": batch})
                rows.append(row)
                stats["late_copy"] += 1
                continue
            row = {
                "property_id": pid, "obs_key": root_key, "observed_at": head["first_seen_at"], "researcher": "mail",
                "kind": "first" if not has_point else "recheck", "point_only": True,
                "listing_state": "ended" if ended else "listed", "price_basis": "asking",
                "asking_price_jpy": int(round(float(price) * 10000)) if price is not None else None,
                "portal": (lk or "").split(":")[0] or None, "listing_key": lk, "listing_confirmed": confirmed,
                "candidate_key": candidate_key_of(head), "sources": sources, "write_batch": batch, "is_test": test,
                "unknown_reasons": {} if price is not None else {"asking_price_jpy": "この便の行に値段が無い"},
            }
            has_point = True
            rows.append(row)
            stats["new"] += 1
            stats["confirmed"] += int(confirmed)
            stats["ended"] += int(ended)
            stats["no_price"] += int(price is None)
    return {"rows": rows, "stats": stats}


# ---------- 本番の読み書き（service_role）
def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def fetch_all(sb: Any, table: str, cols: str, apply_filters=None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    start = 0
    while True:
        q = sb.table(table).select(cols)
        if apply_filters:
            q = apply_filters(q)
        rows = q.range(start, start + 999).execute().data or []
        out += rows
        if len(rows) < 1000:
            return out
        start += 1000


def load(sb: Any) -> tuple[list, list, dict, list]:
    props = fetch_all(sb, "v_re_property_numbers", "property_id,property_no")
    links = fetch_all(sb, "re_property_deal_links", "property_id,deal_id", lambda q: q.is_("closed_at", "null").eq("is_test", False))
    ids = sorted({l["deal_id"] for l in links})
    deals: dict[str, dict[str, Any]] = {}
    for i in range(0, len(ids), 150):
        for d in (sb.table("kurashift_re_deals").select("id,title,price_man,first_seen_at,source,summary_json,property_fingerprint")
                  .in_("id", ids[i:i + 150]).execute().data or []):
            deals[d["id"]] = d
    existing = fetch_all(sb, "v_re_property_price_points", "obs_id", lambda q: q.eq("point_only", True).eq("researcher", "mail"))
    ex_ids = [e["obs_id"] for e in existing]
    ex_rows: list[dict[str, Any]] = []
    for i in range(0, len(ex_ids), 150):
        ex_rows += (sb.table("re_property_observations").select("obs_id,property_id,obs_key,observed_at,researcher,kind,point_only,"
                    "listing_state,price_basis,asking_price_jpy,portal,listing_key,listing_confirmed,candidate_key,sources,unknown_reasons,is_test")
                    .in_("obs_id", ex_ids[i:i + 150]).execute().data or [])
    return props, links, deals, ex_rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="書かずに数だけを出す（既定）")
    ap.add_argument("--apply", action="store_true", help="書く。--test か --real と --batch が要る")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--test", action="store_true", help="試しの印（is_test）で書く")
    mode.add_argument("--real", action="store_true", help="本物を書く")
    ap.add_argument("--batch", default="", help="書いた束の印（取り消しはこの印ごと）")
    a = ap.parse_args()
    if a.apply and (not a.batch or not (a.test or a.real)):
        raise SystemExit("--apply には --batch と、--test か --real のどちらかが要る")
    sb = sb_client()
    props, links, deals, existing = load(sb)
    test = not a.real
    plan = build_rows(props, links, deals, [e for e in existing if e["is_test"] == test], a.batch or "dry-run", test)
    print(json.dumps({"mode": ("apply-test" if a.test else "apply-real") if a.apply else "dry-run", **plan["stats"],
                      "rows_to_write": len(plan["rows"])}, ensure_ascii=False))
    if not a.apply or not plan["rows"]:
        return 0
    for i in range(0, len(plan["rows"]), 100):
        chunk = plan["rows"][i:i + 100]
        sb.table("re_property_observations").upsert(chunk, on_conflict="property_id,obs_key", ignore_duplicates=True).execute()
    print(json.dumps({"written_batch": a.batch, "rows": len(plan["rows"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

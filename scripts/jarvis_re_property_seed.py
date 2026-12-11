#!/usr/bin/env python3
"""物件の一次調査ログの台帳（アイテム365）へ、deals の調査済みの行を写す（試し・1週目）。

- 読む: kurashift_re_deals（select だけ。deals は変えない）
- 書く: re_properties / re_property_observations / re_property_deal_links（insert だけ。
        同じ物件・同じ調査は on conflict で無視＝何度流しても行が増えない）
- 写すのは「裏の取れる値」だけ。deals の列そのもの（price_man など）と、ホークの調査文
  （summary_json.grok）から決まった形で読める値だけ。読めない値は空欄＋unknown_reasons。0 を入れない。
- 写した値ごとに出典を field_sources に残す: 列名 → {deal_id, column, basis}
- 座標は番地まである物件（addr_precision=lot）だけ。国土地理院の住所検索（無料・キー不要）で
  番地の数字まで一致した時だけ入れる。町名止まりは点にしない。
- どの物件を写すかは非公開の選択ファイル（公開リポに住所を置かない）:
    ~/.jarvis_reports/re_property_seed_20_20261211.json

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_re_property_seed.py --select ~/.jarvis_reports/re_property_seed_20_20261211.json          # 見るだけ
  python3 scripts/jarvis_re_property_seed.py --select ~/.jarvis_reports/re_property_seed_20_20261211.json --apply  # 書く

要: JARVIS_SUPABASE_URL, JARVIS_SUPABASE_SERVICE_ROLE_KEY（または JARVIS_SUPABASE_SECRET_KEY）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

JST = timezone(timedelta(hours=9))
VERDICT = {"聞く": "ask", "保留": "hold", "見送り": "pass"}
RID_RE = re.compile(r"^(\d{8})-(\d{4})(?:-[A-Z])?")
ZEN = str.maketrans("０１２３４５６７８９－", "0123456789-")
KANJI_NUM = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}


# --- 文から決まった形で読む（読めなければ None。推測しない） -------------------------

def clean_report_id(v: Any) -> str | None:
    m = RID_RE.match(str(v or "").strip())
    return m.group(0) if m else None


def report_id_to_ts(rid: str) -> str:
    m = RID_RE.match(rid)
    assert m
    dt = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M").replace(tzinfo=JST)
    return dt.isoformat()


def parse_verdict(v: Any) -> tuple[str | None, str | None]:
    s = str(v or "").strip()
    for word, code in VERDICT.items():
        if s.startswith(word):
            note = s if s != word else None
            return code, note
    return None, None


def parse_built_ym(text: str) -> str | None:
    m = re.search(r"(19\d{2}|20\d{2})年\s*(\d{1,2})月", text)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    return f"{y:04d}-{mo:02d}-01" if 1 <= mo <= 12 else None


def parse_structure(text: str) -> str | None:
    if "軽量鉄骨" in text:
        return "light_steel"
    if "木造" in text:
        return "wood"
    if re.search(r"鉄筋|RC造|ＲＣ", text):
        return "rc"
    if re.search(r"鉄骨|S造", text):
        return "steel"
    return None


def first_m2(text: str) -> float | None:
    m = re.search(r"([\d,]+(?:\.\d+)?)\s*㎡", text)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return v if v > 0 else None


def land_kind(text: str) -> str | None:
    if "公簿" in text:
        return "registry"
    if "実測" in text:
        return "survey"
    return None


def parse_land_method(text: str) -> str | None:
    t = text.strip()
    if t.startswith("路線価"):
        return "rosenka"
    if t.startswith("倍率"):
        return "bairitsu"
    return None


def parse_hazard_eval(text: str) -> str | None:
    t = text.strip()
    if t.startswith("注意"):
        return "caution"
    if t.startswith(("除外", "見送り")):
        return "exclude"
    if t.startswith(("問題なし", "なし", "OK", "可")):
        return "ok"
    return None


def first_url(text: str) -> str | None:
    m = re.search(r"https?://[^\s　）)／]+", text)
    return m.group(0) if m else None


# --- Supabase（PostgREST） -------------------------------------------------------

class Rest:
    def __init__(self) -> None:
        self.url = (os.environ.get("JARVIS_SUPABASE_URL") or "").rstrip("/")
        self.key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("JARVIS_SUPABASE_SECRET_KEY") or ""
        if not self.url or not self.key:
            sys.exit("JARVIS_SUPABASE_URL / SERVICE_ROLE_KEY がありません")

    def _req(self, method: str, path: str, body: Any = None, prefer: str | None = None) -> Any:
        headers = {"apikey": self.key, "Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        if prefer:
            headers["Prefer"] = prefer
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(f"{self.url}/rest/v1/{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    def get(self, path: str) -> Any:
        return self._req("GET", path)

    def insert_ignore(self, table: str, rows: list[dict], on_conflict: str) -> list[dict]:
        if not rows:
            return []
        return self._req(
            "POST", f"{table}?on_conflict={on_conflict}", rows,
            prefer="resolution=ignore-duplicates,return=representation",
        ) or []


def fetch_deals(rest: Rest, location: str) -> list[dict]:
    q = urllib.parse.urlencode({
        "select": "id,title,structure,price_man,property_fingerprint,first_seen_at,grok:summary_json->grok",
        "source": "eq.mail_grok",
        "summary_json->grok->>location": f"eq.{location}",
        "order": "first_seen_at.asc",
    })
    return rest.get(f"kurashift_re_deals?{q}") or []


# --- 国土地理院の住所検索（番地まで一致した時だけ） --------------------------------

def norm_addr(s: str) -> str:
    s = s.translate(ZEN)
    s = re.sub(r"([一二三四五六七八九])丁目", lambda m: KANJI_NUM[m.group(1)] + "丁目", s)
    return s.replace("ケ", "ヶ").replace("が", "ヶ")


def gsi_geocode(addr: str, block: str) -> tuple[float, float, str] | None:
    q = urllib.parse.quote(addr)
    req = urllib.request.Request(
        f"https://msearch.gsi.go.jp/address-search/AddressSearch?q={q}",
        headers={"User-Agent": "jarvis-dashboard/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.loads(r.read() or b"[]")
    except Exception:
        return None
    lot = re.match(r"\d+", block.translate(ZEN))
    if not lot:
        return None
    for it in res:
        title = norm_addr(str(it.get("properties", {}).get("title", "")))
        if re.search(rf"(?<!\d){lot.group(0)}(?!\d)", title):
            lon, lat = it["geometry"]["coordinates"]
            return float(lat), float(lon), title
    return None


# --- 組み立て ---------------------------------------------------------------------

def src(deal_id: str, column: str, basis: str | None = None) -> dict:
    d = {"deal_id": deal_id, "column": column}
    if basis:
        d["basis"] = basis
    return d


def build(sel: dict, deals: list[dict], muni: dict[tuple, str], geocode: bool) -> dict:
    """1物件分: property 行・observation 行（report_id ごと）・links を作る。"""
    # report_id ごとに代表の deals 行（最初に届いたメール）を選ぶ
    by_rid: dict[str, list[dict]] = {}
    no_rid: list[dict] = []
    for d in deals:
        rid = clean_report_id((d.get("grok") or {}).get("report_id"))
        (by_rid.setdefault(rid, []) if rid else no_rid).append(d)
    rids = sorted(by_rid)
    latest = by_rid[rids[-1]][0] if rids else None

    pref_code = {"岐阜県": "21", "愛知県": "23", "三重県": "24"}[sel["pref"]]
    code = muni.get((sel["pref"], sel["city"], sel.get("ward")))
    p_sources: dict[str, Any] = {}
    unknown: dict[str, str] = {}
    g = (latest or {}).get("grok") or {}
    lid = (latest or {}).get("id")
    loc_raw = str(g.get("location") or sel["locations"][0])
    p_sources["address_raw"] = src(lid, "summary_json.grok.location") if lid else None

    building = str(g.get("building") or "")
    land = str(g.get("land_area") or "")
    built = parse_built_ym(building)
    structure = parse_structure(building)
    bldg = first_m2(building)
    land_m2 = first_m2(land)
    for col, val, column in (("built_ym", built, "building"), ("structure", structure, "building"),
                             ("bldg_m2", bldg, "building"), ("land_m2", land_m2, "land_area")):
        if val is not None:
            p_sources[col] = src(lid, f"summary_json.grok.{column}", "調査文から決まった形で読んだ")
        else:
            unknown[col] = "調査文に決まった形の値が無い"
    dstruct = (latest or {}).get("structure")
    if dstruct == "戸建":
        ptype = "kodate"
        p_sources["property_type"] = src(lid, "structure")
    else:
        ptype = "other"
        unknown["property_type"] = "deals.structure が空（種別は未分類）"
    if not code:
        unknown["muni_code"] = "コード表と完全一致せず（要確認）"

    prop = {
        "property_key": f"seed20:{sel['key']}",
        "fingerprint": (latest or {}).get("property_fingerprint"),
        "address_raw": loc_raw,
        "pref_code": pref_code,
        "pref_name": sel["pref"],
        "muni_code": code,
        "city_name": sel["city"],
        "ward_name": sel.get("ward"),
        "town": sel.get("town"),
        "block": sel.get("block"),
        "addr_precision": sel["precision"],
        "property_type": ptype,
        "structure": structure,
        "built_ym": built,
        "land_m2": land_m2,
        "land_m2_kind": land_kind(land) if land_m2 else None,
        "bldg_m2": bldg,
        "scope": sel["scope"],
        "is_test": True,
        "field_sources": {k: v for k, v in p_sources.items() if v},
        "unknown_reasons": unknown,
    }
    if sel["precision"] == "lot" and geocode:
        addr = f"{sel['pref']}{sel['city']}{sel.get('ward') or ''}{sel.get('town') or ''}{sel.get('block') or ''}"
        hit = gsi_geocode(addr, sel.get("block") or "")
        if hit:
            prop["lat"], prop["lon"] = round(hit[0], 6), round(hit[1], 6)
            prop["geo_source"] = f"gsi_address_search:{hit[2]}"
        else:
            unknown["lat"] = "国土地理院の住所検索で番地まで一致せず（点にしない）"

    obs: list[dict] = []
    links: list[dict] = []
    prev_price = None
    for i, rid in enumerate(rids):
        d = by_rid[rid][0]
        g = d.get("grok") or {}
        did = d["id"]
        fs: dict[str, Any] = {"observed_at": src(did, "summary_json.grok.report_id", rid)}
        un: dict[str, str] = {}
        price = None
        pm = d.get("price_man")
        if pm is not None and float(pm) > 0:
            price = int(round(float(pm) * 10000))
            fs["asking_price_jpy"] = src(did, "price_man", f"{pm} 万円 × 10,000")
        else:
            un["asking_price_jpy"] = "deals.price_man が空か 0"
        verdict, note = parse_verdict(g.get("listen_value"))
        if not verdict:
            continue  # 判定が読めない時点は写さない（必須列）
        fs["verdict"] = src(did, "summary_json.grok.listen_value")
        reason = str(g.get("reason_line") or "").strip() or None
        if reason:
            fs["verdict_reason"] = src(did, "summary_json.grok.reason_line")
        else:
            un["verdict_reason"] = "調査文に理由が無い"
        lm = parse_land_method(str(g.get("land_method") or ""))
        if lm:
            fs["land_method"] = src(did, "summary_json.grok.land_method")
        he = parse_hazard_eval(str(g.get("hazard_eval") or ""))
        if he:
            fs["hazard_eval"] = src(did, "summary_json.grok.hazard_eval")
        url = first_url(str(g.get("url") or ""))
        if url:
            fs["listing_url"] = src(did, "summary_json.grok.url")
        for col in ("rosenka_yen_m2_min", "land_value_jpy_min", "rent_month_jpy", "repair_est_jpy"):
            un[col] = "調査文は幅・補正・注記つきの文章で、決まった形の数値で読めない（原文は raw）"
        if i == 0:
            kind = "first"
        elif price is not None and prev_price is not None and price != prev_price:
            kind = "price_change"
        else:
            kind = "recheck"
        if price is not None:
            prev_price = price
        obs.append({
            "obs_key": f"grok:{rid}",
            "observed_at": report_id_to_ts(rid),
            "researcher": "hawk",
            "report_id": rid,
            "kind": kind,
            "portal": (str(g.get("portal") or "").strip() or None),
            "listing_url": url,
            "asking_price_jpy": price,
            "land_method": lm,
            "hazard_eval": he,
            "verdict": verdict,
            "verdict_note": note,
            "verdict_reason": reason,
            "field_sources": fs,
            "unknown_reasons": un,
            "raw": {"deal_id": did, "grok": g},
            "is_test": True,
            "_deal_ids": [x["id"] for x in by_rid[rid]],
        })
    for d in no_rid:
        links.append({"deal_id": d["id"], "link_kind": "duplicate_mail", "is_test": True})
    return {"prop": prop, "obs": obs, "links": links}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--select", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--no-geocode", action="store_true")
    args = ap.parse_args()

    rest = Rest()
    sel_all = json.load(open(os.path.expanduser(args.select)))["properties"]
    muni_rows = rest.get("jp_municipalities?select=muni_code,pref_name,city_name,ward_name") or []
    muni = {(r["pref_name"], r["city_name"], r["ward_name"]): r["muni_code"] for r in muni_rows}

    stats = {"properties": 0, "props_inserted": 0, "obs": 0, "obs_inserted": 0, "links": 0, "links_inserted": 0}
    for sel in sel_all:
        deals: list[dict] = []
        for loc in sel["locations"]:
            deals.extend(fetch_deals(rest, loc))
        if not deals:
            print(f"! {sel['key']}: deals に一致なし", file=sys.stderr)
            continue
        b = build(sel, deals, muni, geocode=not args.no_geocode)
        stats["properties"] += 1
        stats["obs"] += len(b["obs"])
        print(f"- {sel['key']}: obs={len(b['obs'])} " + " → ".join(
            f"{o['report_id']}:{o['verdict']}:{o['asking_price_jpy']}" for o in b["obs"]))
        if not args.apply:
            continue
        ins = rest.insert_ignore("re_properties", [b["prop"]], "property_key")
        stats["props_inserted"] += len(ins)
        pid = rest.get(f"re_properties?select=property_id&property_key=eq.{urllib.parse.quote(b['prop']['property_key'])}")[0]["property_id"]
        rows = [{**{k: v for k, v in o.items() if not k.startswith("_")}, "property_id": pid} for o in b["obs"]]
        stats["obs_inserted"] += len(rest.insert_ignore("re_property_observations", rows, "property_id,obs_key"))
        got = rest.get(f"re_property_observations?select=obs_id,obs_key&property_id=eq.{pid}") or []
        ids = {r["obs_key"]: r["obs_id"] for r in got}
        links = []
        for o in b["obs"]:
            for j, did in enumerate(o["_deal_ids"]):
                links.append({"property_id": pid, "obs_id": ids.get(o["obs_key"]), "deal_id": did,
                              "link_kind": "source" if j == 0 else "duplicate_mail", "is_test": True})
        links += [{**x, "property_id": pid, "obs_id": None} for x in b["links"]]
        stats["links"] += len(links)
        stats["links_inserted"] += len(rest.insert_ignore("re_property_deal_links", links, "property_id,deal_id"))
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

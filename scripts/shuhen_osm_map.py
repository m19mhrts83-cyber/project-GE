#!/usr/bin/env python3
"""周辺MAP — OpenStreetMap 版（Google マップの画面・API を使わない）.

地図の土台・施設の位置・徒歩分数を OpenStreetMap のデータから手元で作る。

  データ   : Geofabrik の地域抽出（.osm.pbf、ODbL）を一度だけダウンロードして手元で読む。
             公式タイル（tile.openstreetmap.org）・Overpass 本家・公開ルーティングは使わない。
  住所→位置: 国土地理院の住所検索（無料・キーなし）→ 見つからなければ Nominatim（1件/秒・キャッシュ）。
  施設→位置: 手元データの名前一致 → 見つからなければ Nominatim。facts で lat/lng 指定も可。
  徒歩分数 : 手元データの道路網で最短経路（ダイクストラ）。道のり 80m=1分、1分未満は切り上げ。
  出力     : base.png（道路・線路・川・公園・縮尺・出典だけ。文字なし）
             map.svg（土台・ピン・文字を層で分けたもの。文字は <text> なので後から直せる）
             map.pptx（base.png ＋ ピン図形 ＋ 文字のテキストボックス。PowerPoint で直せる）
             preview.png（確認用に全部を重ねた画像）／points.json（位置・道のり・分数）
  出典     : 「© OpenStreetMap contributors」と URL を地図画像の右下に必ず入れる。

使い方:
  python scripts/shuhen_osm_map.py --spec spec.json --out out_dir
  python scripts/shuhen_osm_map.py --address "愛知県名古屋市中区三の丸三丁目1番1号" --name 物件A \\
      --place "市役所駅" --place "名古屋城" --out out_dir

spec.json の形:
  {"name": "物件A", "address": "...", "lat": null, "lng": null,
   "places": [{"name": "地下鉄「市役所」駅", "query": "市役所駅", "short": "市役所駅",
               "lat": null, "lng": null, "coord_source": null,
               "walk_to": null, "show_min": true, "display_min": null}]}
  - display_min: 地図に出す分数（本人が決めた値。数字だけなら「徒歩N分」）。空なら測った値を出す。
    測った値は points.json と measured.md に「参考」として別に残る（表示の分数とは混ぜない）
  - show_min: false なら名前だけ（分数を出さない）
  - lat/lng + coord_source: OSM に無い施設を手で足す（OSM 本体は編集しない）。出典を必ず書く
  - walk_to: {"lat", "lng", "ref"} 道のりを測る行き先（駅の出入口など）。ピンの位置は lat/lng のまま

必要なもの: pip install osmium pillow python-pptx（無料）。データは
  curl -L -o ~/.cache/shuhen_osm/chubu-latest.osm.pbf https://download.geofabrik.de/asia/japan/chubu-latest.osm.pbf
環境変数: SHUHEN_OSM_PBF（.osm.pbf の場所）, SHUHEN_FONT（日本語フォント）, SHUHEN_OSM_CACHE（キャッシュ）。
秘密値は使わない。
"""
from __future__ import annotations

import argparse
import glob
import gzip
import hashlib
import heapq
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WALK_M_PER_MIN = 80.0
USER_AGENT = "shuhen-osm-map/1.0 (rental flyer; low volume; contact via repository owner)"
CACHE_DIR = Path(os.environ.get("SHUHEN_OSM_CACHE") or (Path.home() / ".cache" / "shuhen_osm"))
DEFAULT_PBF = CACHE_DIR / "chubu-latest.osm.pbf"
CREDIT = "© OpenStreetMap contributors"
CREDIT_URL = "openstreetmap.org/copyright"

# A4 横（297×210mm）。SVG の座標は 150dpi 相当、PNG は 300dpi 相当で出す。
PAGE_W, PAGE_H = 1754, 1240
PNG_SCALE = 2

PALETTE = {
    "paper": "#f4ecdc",
    "green": "#d6e4bf",
    "wood": "#c9dcae",
    "water": "#b9d6e6",
    "water_line": "#9cc4dc",
    "road_casing": "#cdbfa6",
    "road": "#ffffff",
    "road_major": "#fbe3b0",
    "rail_dark": "#555555",
    "rail_light": "#ffffff",
    "route": "#d9534f",
    "pin_prop": "#c0392b",
    "pin": "#2c6e9b",
    "text": "#333333",
    "halo": "#ffffff",
}

ROAD_WIDTH = {  # SVG 単位（150dpi の px）
    "motorway": 9, "trunk": 9, "primary": 8, "secondary": 7, "tertiary": 6,
    "motorway_link": 4, "trunk_link": 4, "primary_link": 4, "secondary_link": 4, "tertiary_link": 4,
    "unclassified": 4, "residential": 4, "living_street": 3.5, "road": 3.5, "service": 2.2,
    "pedestrian": 2.5,
}
MAJOR = {"motorway", "trunk", "primary", "secondary"}
NO_WALK = {"motorway", "motorway_link", "construction", "proposed", "abandoned", "raceway", "bus_guideway"}
POI_KEYS = ("amenity", "shop", "railway", "public_transport", "highway", "leisure", "tourism", "office")


# ---------------------------------------------------------------- 小道具
def walk_minutes(meters: float) -> int:
    """道のり 80m=1分。1分未満は切り上げ（不動産の表示ルール）。"""
    return max(1, int(math.ceil(meters / WALK_M_PER_MIN - 1e-9)))


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\s・「」『』()（）\"'.,、。\-ー―]", "", s)
    return s


def find_font(bold: bool = False) -> Optional[str]:
    env = os.environ.get("SHUHEN_FONT")
    if env and Path(env).exists():
        return env
    pats = (["*YuGothic-Bold.otf", "*BIZ_UDGothic*.ttc"] if bold else ["*BIZ_UDGothic*.ttc", "*YuGothic-Medium.otf"]) + [
        "*ヒラギノ角ゴシック W6.ttc" if bold else "*ヒラギノ角ゴシック W3.ttc",
        "*NotoSansCJK*.ttc", "*NotoSansJP*",
    ]
    roots = ["/System/Library/AssetsV2", "/System/Library/Fonts", "/Library/Fonts", str(Path.home() / "Library/Fonts"),
             "/usr/share/fonts"]
    for pat in pats:
        for root in roots:
            hits = glob.glob(os.path.join(root, "**", pat), recursive=True)
            if hits:
                return sorted(hits)[0]
    return None


def _cache_get(kind: str, key: str) -> Any:
    p = CACHE_DIR / kind / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def _cache_put(kind: str, key: str, value: Any) -> None:
    d = CACHE_DIR / kind
    d.mkdir(parents=True, exist_ok=True)
    (d / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")).write_text(
        json.dumps(value, ensure_ascii=False), encoding="utf-8")


_last_nominatim = [0.0]


def http_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ja"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


# ---------------------------------------------------------------- 位置を求める
def geocode_address(address: str) -> Optional[Dict[str, Any]]:
    """国土地理院の住所検索 → Nominatim。結果はキャッシュする。"""
    hit = _cache_get("geocode", address)
    if hit:
        return hit
    res = None
    try:
        url = "https://msearch.gsi.go.jp/address-search/AddressSearch?q=" + urllib.parse.quote(address)
        data = http_json(url) or []
        if data:
            lng, lat = data[0]["geometry"]["coordinates"][:2]
            res = {"lat": float(lat), "lng": float(lng), "source": "国土地理院 住所検索",
                   "matched": data[0].get("properties", {}).get("title", "")}
    except Exception as e:  # noqa: BLE001
        print(f"WARN GSI geocode failed: {e}", file=sys.stderr)
    if not res:
        res = nominatim_search(address)
    if res:
        _cache_put("geocode", address, res)
    return res


def nominatim_search(q: str, around: Optional[Tuple[float, float]] = None, km: float = 4.0) -> Optional[Dict[str, Any]]:
    key = f"{q}|{around}|{km}"
    hit = _cache_get("nominatim", key)
    if hit is not None:
        return hit or None
    params = {"q": q, "format": "jsonv2", "limit": "1", "accept-language": "ja", "countrycodes": "jp"}
    if around:
        dlat = km / 111.0
        dlng = km / (111.0 * math.cos(math.radians(around[0])))
        params["viewbox"] = f"{around[1]-dlng},{around[0]+dlat},{around[1]+dlng},{around[0]-dlat}"
        params["bounded"] = "1"
    wait = 1.1 - (time.time() - _last_nominatim[0])  # 1件/秒の上限を守る
    if wait > 0:
        time.sleep(wait)
    _last_nominatim[0] = time.time()
    try:
        data = http_json("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(params))
    except Exception as e:  # noqa: BLE001
        print(f"WARN nominatim failed: {e}", file=sys.stderr)
        return None
    res = None
    if data:
        res = {"lat": float(data[0]["lat"]), "lng": float(data[0]["lon"]), "source": "Nominatim",
               "matched": data[0].get("display_name", "")}
    _cache_put("nominatim", key, res or {})
    return res


# ---------------------------------------------------------------- 手元データを読む
class Area:
    """物件の周り（四角）の道路・線路・川・公園・名前つき施設."""

    def __init__(self) -> None:
        self.roads: List[Dict[str, Any]] = []    # {"cls", "coords":[(lat,lng)], "nodes":[id], "walk":bool}
        self.rails: List[List[Tuple[float, float]]] = []
        self.waterways: List[List[Tuple[float, float]]] = []
        self.polys: List[Dict[str, Any]] = []    # {"kind": green|wood|water, "rings": [[(lat,lng)]]}
        self.pois: List[Dict[str, Any]] = []     # {"name", "lat", "lng", "tags"}

    def to_json(self) -> Dict[str, Any]:
        return self.__dict__

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Area":
        a = cls()
        a.roads = d["roads"]
        a.rails = d["rails"]
        a.waterways = d["waterways"]
        a.polys = d["polys"]
        a.pois = d["pois"]
        return a


def bbox_around(lat: float, lng: float, km: float) -> Tuple[float, float, float, float]:
    dlat = km / 111.0
    dlng = km / (111.32 * math.cos(math.radians(lat)))
    return (lat - dlat, lng - dlng, lat + dlat, lng + dlng)


def load_area(bbox: Tuple[float, float, float, float], pbf: Path) -> Area:
    """pbf から四角の中だけ取り出す。結果は gzip JSON でキャッシュ（同じ pbf・同じ四角なら再利用）."""
    if not pbf.exists():
        raise RuntimeError(
            f"OSM データがありません: {pbf}\n"
            "  curl -L -o ~/.cache/shuhen_osm/chubu-latest.osm.pbf "
            "https://download.geofabrik.de/asia/japan/chubu-latest.osm.pbf")
    key = f"{pbf.resolve()}|{pbf.stat().st_mtime}|{','.join('%.5f' % v for v in bbox)}"
    cp = CACHE_DIR / "area" / (hashlib.sha1(key.encode()).hexdigest() + ".json.gz")
    if cp.exists():
        return Area.from_json(json.loads(gzip.decompress(cp.read_bytes())))
    try:
        import osmium  # type: ignore
    except ImportError as e:
        raise RuntimeError("pyosmium が必要です: pip install osmium") from e

    s, w, n, e = bbox

    def inside(lat: float, lng: float) -> bool:
        return s <= lat <= n and w <= lng <= e

    area = Area()
    t0 = time.time()
    fp = (osmium.FileProcessor(str(pbf))
          .with_locations()
          .with_areas()
          .with_filter(osmium.filter.KeyFilter("highway", "railway", "waterway", "natural", "leisure",
                                               "landuse", "name", "water")))
    for o in fp:
        tags = {t.k: t.v for t in o.tags}
        if o.is_node():
            if "name" in tags and any(k in tags for k in POI_KEYS):
                loc = o.location
                if loc.valid() and inside(loc.lat, loc.lon):
                    area.pois.append({"name": tags["name"], "lat": loc.lat, "lng": loc.lon, "tags": _poi_tags(tags)})
        elif o.is_way():
            try:
                f0 = o.nodes[0]
                # 早めに捨てる: 最初の点が四角から 0.15 度（約15km）以上離れた短い道は見ない
                if len(o.nodes) < 300 and not (s - 0.15 <= f0.lat <= n + 0.15 and w - 0.15 <= f0.lon <= e + 0.15):
                    continue
                pts = [(nd.lat, nd.lon) for nd in o.nodes]
            except Exception:  # noqa: BLE001  位置がないノード（範囲外の切れ端）
                continue
            if not pts or not any(inside(la, lo) for la, lo in pts):
                continue
            hw = tags.get("highway")
            if hw and hw not in ("proposed", "construction", "abandoned"):
                walk = hw not in NO_WALK and tags.get("foot") != "no" and tags.get("access") not in ("private", "no")
                area.roads.append({"cls": hw, "coords": pts, "nodes": [nd.ref for nd in o.nodes], "walk": walk,
                                   "tunnel": tags.get("tunnel") in ("yes", "building_passage"),
                                   "area": tags.get("area") == "yes"})
            rw = tags.get("railway")
            if rw in ("rail", "subway", "light_rail", "narrow_gauge", "monorail") and tags.get("tunnel") != "yes" \
                    and tags.get("service") not in ("yard", "siding", "spur"):
                area.rails.append(pts)
            if tags.get("waterway") in ("river", "canal", "stream") and tags.get("tunnel") != "culvert":
                area.waterways.append(pts)
            if "name" in tags and any(k in tags for k in POI_KEYS) and len(pts) > 2:
                la = sum(p[0] for p in pts) / len(pts)
                lo = sum(p[1] for p in pts) / len(pts)
                if inside(la, lo):
                    area.pois.append({"name": tags["name"], "lat": la, "lng": lo, "tags": _poi_tags(tags),
                                      "outline": pts[:: max(1, len(pts) // 200)]})
        elif o.is_area():
            kind = _area_kind(tags)
            if not kind and not ("name" in tags and any(k in tags for k in POI_KEYS)):
                continue
            rings = []
            try:
                for outer in o.outer_rings():
                    rings.append([(nd.lat, nd.lon) for nd in outer])
                    for inner in o.inner_rings(outer):
                        rings.append([(nd.lat, nd.lon) for nd in inner])
            except Exception:  # noqa: BLE001
                continue
            if not rings or not any(inside(la, lo) for r in rings for la, lo in r[:: max(1, len(r) // 50)]):
                # 大きな公園は外周が範囲外でも中が範囲に入る。外接四角で重なりを見る
                lats = [p[0] for r in rings for p in r] or [0]
                lngs = [p[1] for r in rings for p in r] or [0]
                if max(lats) < s or min(lats) > n or max(lngs) < w or min(lngs) > e:
                    continue
            if kind:
                area.polys.append({"kind": kind, "rings": rings})
            if "name" in tags and any(k in tags for k in POI_KEYS) and not o.from_way():
                ring = rings[0]
                area.pois.append({"name": tags["name"], "lat": sum(p[0] for p in ring) / len(ring),
                                  "lng": sum(p[1] for p in ring) / len(ring), "tags": _poi_tags(tags),
                                  "outline": ring[:: max(1, len(ring) // 200)]})
    print(f"loaded OSM area in {time.time()-t0:.0f}s: roads={len(area.roads)} pois={len(area.pois)} "
          f"polys={len(area.polys)}", file=sys.stderr)
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_bytes(gzip.compress(json.dumps(area.to_json(), ensure_ascii=False).encode("utf-8")))
    return area


def _poi_tags(tags: Dict[str, str]) -> Dict[str, str]:
    return {k: tags[k] for k in POI_KEYS + ("branch", "operator") if k in tags}


def _area_kind(tags: Dict[str, str]) -> Optional[str]:
    if tags.get("natural") == "water" or tags.get("landuse") in ("reservoir", "basin") or "water" in tags \
            or tags.get("waterway") == "riverbank":
        return "water"
    if tags.get("natural") == "wood" or tags.get("landuse") == "forest":
        return "wood"
    if tags.get("leisure") in ("park", "garden", "playground", "pitch", "golf_course") or \
            tags.get("landuse") in ("grass", "meadow", "recreation_ground", "cemetery", "village_green"):
        return "green"
    return None


# ---------------------------------------------------------------- 施設を探す
def poi_kind(tags: Dict[str, str]) -> str:
    if tags.get("railway") in ("station", "halt") or tags.get("public_transport") == "station":
        return "station"
    if tags.get("highway") == "bus_stop" or tags.get("public_transport") in ("platform", "stop_position") \
            and "railway" not in tags:
        return "bus"
    if tags.get("leisure") in ("park", "garden", "nature_reserve"):
        return "park"
    return "other"


def wanted_kind(*texts: Optional[str]) -> Optional[str]:
    blob = " ".join(t for t in texts if t)
    if "バス" in blob:
        return "bus"
    if "駅" in blob:
        return "station"
    if "公園" in blob or "緑地" in blob:
        return "park"
    return None


def match_poi(area: Area, query: str, near: Tuple[float, float], kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """名前で探す。kind（station/bus）があればその種類だけ。同点なら物件に近い方."""
    q = norm_name(query)
    if kind == "station" and q.endswith("駅"):
        q = q[:-1]
    if not q:
        return None
    best = None
    for p in area.pois:
        if kind and poi_kind(p["tags"]) != kind:
            continue
        n = norm_name(p["name"] + p["tags"].get("branch", ""))
        n0 = norm_name(p["name"])
        if kind == "station" and n0.endswith("駅"):
            n0 = n0[:-1]
            n = n0 + norm_name(p["tags"].get("branch", ""))
        if q in (n, n0):
            score = 0
        elif q in n:
            score = 1
        elif n0 and n0 in q and len(n0) >= max(3, len(q) * 0.6):
            # 「コンビニA名駅店」に対する「コンビニA」程度まで。
            # 「スーパーB桜山店」に対する「桜山」（駅）は短すぎるので採らない
            score = 2
        else:
            continue
        d = haversine_m(near[0], near[1], p["lat"], p["lng"])
        cand = (score, d, p)
        if best is None or cand[:2] < best[:2]:
            best = cand
    if not best:
        return None
    p = best[2]
    matched = p["name"] + (" " + p["tags"]["branch"] if p["tags"].get("branch") else "")
    return {"lat": p["lat"], "lng": p["lng"], "source": "OSM 名前一致" + ("" if best[0] == 0 else "（部分）"),
            "matched": matched, "outline": p.get("outline")}


def resolve_place(area: Area, place: Dict[str, Any], near: Tuple[float, float]) -> Dict[str, Any]:
    row = dict(place)
    if row.get("lat") is not None and row.get("lng") is not None:
        row.update({"ok": True, "source": row.get("coord_source") or row.get("source") or "手入力（出典未記入）"})
        return row
    kind = wanted_kind(row.get("name"), row.get("short"), row.get("category"))
    for q in [row.get("query"), row.get("short"), row.get("name")]:
        if not q:
            continue
        hit = match_poi(area, q, near, kind)
        if hit:
            row.update(hit)
            row["ok"] = True
            return row
    for q in [row.get("query"), row.get("name")]:
        if not q:
            continue
        hit = nominatim_search(q, around=near)
        if hit:
            row.update(hit)
            row["ok"] = True
            return row
    row["ok"] = False
    return row


# ---------------------------------------------------------------- 徒歩の道のり
class WalkGraph:
    def __init__(self, area: Area) -> None:
        self.adj: Dict[int, List[Tuple[int, float]]] = {}
        self.pos: Dict[int, Tuple[float, float]] = {}
        for r in area.roads:
            if not r["walk"]:
                continue
            ids, pts = r["nodes"], r["coords"]
            for i in range(len(ids)):
                self.pos[ids[i]] = (pts[i][0], pts[i][1])
            for i in range(len(ids) - 1):
                d = haversine_m(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
                self.adj.setdefault(ids[i], []).append((ids[i + 1], d))
                self.adj.setdefault(ids[i + 1], []).append((ids[i], d))
        self._grid: Dict[Tuple[int, int], List[int]] = {}
        for nid, (la, lo) in self.pos.items():
            self._grid.setdefault((int(la * 500), int(lo * 500)), []).append(nid)

    def nearest(self, lat: float, lng: float, targets: Optional[List[Tuple[float, float]]] = None) -> Tuple[int, float]:
        """一番近い道路の点。targets（施設の外周）があればその中で道路に一番近い点を使う."""
        pts = targets or [(lat, lng)]
        best = (-1, float("inf"))
        for (la, lo) in pts:
            gx, gy = int(la * 500), int(lo * 500)
            for ring in range(0, 6):
                found = False
                for dx in range(-ring, ring + 1):
                    for dy in range(-ring, ring + 1):
                        if max(abs(dx), abs(dy)) != ring:
                            continue
                        for nid in self._grid.get((gx + dx, gy + dy), ()):
                            d = haversine_m(la, lo, *self.pos[nid])
                            if d < best[1]:
                                best = (nid, d)
                                found = True
                if found and ring >= 1:
                    break
        return best

    def dijkstra(self, src: int) -> Tuple[Dict[int, float], Dict[int, int]]:
        dist = {src: 0.0}
        prev: Dict[int, int] = {}
        pq = [(0.0, src)]
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist.get(u, float("inf")):
                continue
            for v, w in self.adj.get(u, ()):
                nd = d + w
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        return dist, prev

    def path(self, prev: Dict[int, int], dst: int) -> List[Tuple[float, float]]:
        out = [self.pos[dst]]
        while dst in prev:
            dst = prev[dst]
            out.append(self.pos[dst])
        return out[::-1]


# ---------------------------------------------------------------- 図にする
class Projector:
    """Web メルカトルで緯度経度 → ページ上の点。"""

    def __init__(self, pts: List[Tuple[float, float]], w: int, h: int, margin: float = 0.12,
                 min_span_m: float = 900.0) -> None:
        xs = [self._x(lng) for _, lng in pts]
        ys = [self._y(lat) for lat, _ in pts]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        lat0 = sum(p[0] for p in pts) / len(pts)
        m_per_unit = 2 * math.pi * 6378137 * math.cos(math.radians(lat0)) / (2 * math.pi)
        span_x = max(max(xs) - min(xs), min_span_m / m_per_unit)
        span_y = max(max(ys) - min(ys), min_span_m / m_per_unit * h / w)
        k = min(w * (1 - 2 * margin) / span_x, h * (1 - 2 * margin) / span_y)
        self.k, self.cx, self.cy, self.w, self.h = k, cx, cy, w, h
        self.m_per_px = m_per_unit / k

    @staticmethod
    def _x(lng: float) -> float:
        return math.radians(lng)

    @staticmethod
    def _y(lat: float) -> float:
        return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))

    def __call__(self, lat: float, lng: float) -> Tuple[float, float]:
        return ((self._x(lng) - self.cx) * self.k + self.w / 2, -(self._y(lat) - self.cy) * self.k + self.h / 2)

    def latlng_bbox(self, pad_px: float = 0) -> Tuple[float, float, float, float]:
        def inv(px: float, py: float) -> Tuple[float, float]:
            lng = math.degrees((px - self.w / 2) / self.k + self.cx)
            lat = math.degrees(2 * math.atan(math.exp(-(py - self.h / 2) / self.k + self.cy)) - math.pi / 2)
            return lat, lng
        la1, lo1 = inv(-pad_px, self.h + pad_px)
        la2, lo2 = inv(self.w + pad_px, -pad_px)
        return (la1, lo1, la2, lo2)


def _nice_scale(m_per_px: float, target_px: float = 220) -> Tuple[int, float]:
    raw = m_per_px * target_px
    for v in (50, 100, 200, 250, 500, 1000, 2000, 5000):
        if v >= raw * 0.6:
            return v, v / m_per_px
    return 5000, 5000 / m_per_px


def build_base_shapes(area: Area, proj: Projector, routes: List[List[Tuple[float, float]]],
                      palette: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """文字を含まない地図の図形（描く順）。palette で色を差し替えられる（v2 のセピア白地図など）."""
    pal = {**PALETTE, **(palette or {})}
    sh: List[Dict[str, Any]] = []

    def P(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
        return [proj(la, lo) for la, lo in pts]

    for kind in ("green", "wood", "water"):
        for poly in area.polys:
            if poly["kind"] == kind:
                sh.append({"t": "poly", "rings": [P(r) for r in poly["rings"]], "fill": pal[kind]})
    for ww in area.waterways:
        sh.append({"t": "line", "pts": P(ww), "w": 3, "c": pal["water_line"]})
    roads = [r for r in area.roads if r["cls"] in ROAD_WIDTH and not r.get("area") and not r.get("tunnel")]
    order = sorted(roads, key=lambda r: ROAD_WIDTH[r["cls"]])
    for r in order:
        sh.append({"t": "line", "pts": P(r["coords"]), "w": ROAD_WIDTH[r["cls"]] + 2.4, "c": pal["road_casing"]})
    for r in order:
        c = pal["road_major"] if r["cls"] in MAJOR else pal["road"]
        sh.append({"t": "line", "pts": P(r["coords"]), "w": ROAD_WIDTH[r["cls"]], "c": c})
    for rl in area.rails:
        sh.append({"t": "line", "pts": P(rl), "w": 6, "c": pal["rail_dark"]})
        sh.append({"t": "line", "pts": P(rl), "w": 3.2, "c": pal["rail_light"], "dash": (14, 14)})
    for rt in routes:
        # 下の道路が透けて見えるよう、ふちは付けずに点線だけ重ねる（道なりと分かるように）
        sh.append({"t": "line", "pts": P(rt), "w": 5, "c": pal["route"], "dash": (3, 8), "cap": "round"})
    return sh


def furniture(proj: Projector) -> List[Dict[str, Any]]:
    """縮尺・方位・出典。出典は必ず画像に入れる。"""
    meters, px = _nice_scale(proj.m_per_px)
    x0, y0 = 40, PAGE_H - 46
    label = f"{meters // 1000}km" if meters >= 1000 else f"{meters}m"
    return [
        {"t": "rect", "x": x0 - 14, "y": y0 - 40, "w": px + 28, "h": 58, "fill": "#ffffff", "opacity": 0.75},
        {"t": "line", "pts": [(x0, y0), (x0 + px, y0)], "w": 5, "c": "#333333"},
        {"t": "line", "pts": [(x0, y0 - 9), (x0, y0 + 2)], "w": 3, "c": "#333333"},
        {"t": "line", "pts": [(x0 + px, y0 - 9), (x0 + px, y0 + 2)], "w": 3, "c": "#333333"},
        {"t": "text", "x": x0 + px / 2, "y": y0 - 14, "s": label, "size": 22, "anchor": "middle", "id": "scale"},
        {"t": "north", "x": PAGE_W - 60, "y": 70},
        {"t": "rect", "x": PAGE_W - 560, "y": PAGE_H - 44, "w": 548, "h": 36, "fill": "#ffffff", "opacity": 0.8},
        {"t": "text", "x": PAGE_W - 22, "y": PAGE_H - 19, "s": f"地図データ {CREDIT}  {CREDIT_URL}", "size": 18,
         "anchor": "end", "id": "credit"},
    ]


def layout_labels(pins: List[Dict[str, Any]]) -> None:
    """文字の置き場所を決める（ピンと他の文字に重ならない所を8方向から選ぶ）。"""
    boxes: List[Tuple[float, float, float, float]] = [(p["x"] - 22, p["y"] - 48, p["x"] + 22, p["y"] + 4) for p in pins]
    boxes.append((PAGE_W - 570, PAGE_H - 60, PAGE_W, PAGE_H))  # 出典
    boxes.append((0, PAGE_H - 100, 360, PAGE_H))  # 縮尺
    for p in pins:
        fs = 30 if p["is_property"] else 24
        lines = [p["label"]] + ([p["sub"]] if p.get("sub") else [])
        tw = max(_text_w(s, fs) for s in lines) + 20
        th = fs * 1.3 * len(lines) + 14
        cands = []
        for dx, dy in ((30, -60), (30, -10), (-30 - tw, -60), (-30 - tw, -10), (-tw / 2, 14), (-tw / 2, -62 - th),
                       (60, -110), (-60 - tw, -110), (60, 40), (-60 - tw, 40)):
            bx, by = p["x"] + dx, p["y"] + dy
            b = (bx, by, bx + tw, by + th)
            off = max(0, -b[0]) + max(0, -b[1]) + max(0, b[2] - PAGE_W) + max(0, b[3] - PAGE_H)
            ov = sum(_overlap(b, o) for o in boxes)
            cands.append((ov + off * 50, abs(dx) + abs(dy), b))
        cands.sort(key=lambda c: (c[0], c[1]))
        b = cands[0][2]
        boxes.append(b)
        p["box"] = b
        p["font"] = fs


def _text_w(s: str, fs: float) -> float:
    return sum(fs if unicodedata.east_asian_width(ch) in "WFA" else fs * 0.58 for ch in s)


def _overlap(a: Tuple[float, ...], b: Tuple[float, ...]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


# ---------------------------------------------------------------- SVG
def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _svg_shape(s: Dict[str, Any]) -> str:
    t = s["t"]
    if t == "poly":
        d = " ".join("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in r) + " Z" for r in s["rings"] if len(r) > 2)
        return f'<path d="{d}" fill="{s["fill"]}" fill-rule="evenodd"/>'
    if t == "line":
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in s["pts"])
        dash = f' stroke-dasharray="{s["dash"][0]} {s["dash"][1]}"' if s.get("dash") else ""
        op = f' stroke-opacity="{s["opacity"]}"' if s.get("opacity") else ""
        cap = s.get("cap") or ("butt" if s.get("dash") else "round")
        return (f'<polyline points="{pts}" fill="none" stroke="{s["c"]}" stroke-width="{s["w"]}"'
                f' stroke-linecap="{cap}" stroke-linejoin="round"{dash}{op}/>')
    if t == "rect":
        return (f'<rect x="{s["x"]:.1f}" y="{s["y"]:.1f}" width="{s["w"]:.1f}" height="{s["h"]:.1f}" rx="6"'
                f' fill="{s["fill"]}" fill-opacity="{s.get("opacity", 1)}"/>')
    if t == "text":
        return (f'<text id="{s.get("id", "")}" x="{s["x"]:.1f}" y="{s["y"]:.1f}" font-size="{s["size"]}"'
                f' text-anchor="{s.get("anchor", "start")}" fill="{PALETTE["text"]}">{_esc(s["s"])}</text>')
    if t == "north":
        x, y = s["x"], s["y"]
        return (f'<g><polygon points="{x},{y-38} {x-16},{y+14} {x},{y+4} {x+16},{y+14}" fill="#333"/>'
                f'<text x="{x}" y="{y+44}" font-size="26" text-anchor="middle" fill="#333">N</text></g>')
    return ""


def write_svg(path: Path, base: List[Dict[str, Any]], furn: List[Dict[str, Any]], pins: List[Dict[str, Any]]) -> None:
    font = "'BIZ UDPGothic','BIZ UDGothic','Hiragino Sans','Yu Gothic','Noto Sans JP',sans-serif"
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {PAGE_W} {PAGE_H}" width="297mm" height="210mm"'
           f' font-family="{font}">',
           f'<title>周辺MAP（地図データ {CREDIT}）</title>',
           f'<rect id="paper" width="{PAGE_W}" height="{PAGE_H}" fill="{PALETTE["paper"]}"/>',
           '<g id="base-map">'] + [_svg_shape(s) for s in base] + ['</g>', '<g id="furniture">'] + \
          [_svg_shape(s) for s in furn] + ['</g>', '<g id="pins">']
    for p in pins:
        out.append(_svg_pin(p))
    out.append('</g>')
    out.append('<g id="labels" stroke-linejoin="round">')
    for p in pins:
        x0, y0, x1, y1 = p["box"]
        fs = p["font"]
        ax = min(max(p["x"], x0), x1)
        ay = min(max(p["y"] - 22, y0), y1)
        out.append(f'<g id="label-{_esc(p["id"])}">')
        out.append(f'<line x1="{p["x"]:.1f}" y1="{p["y"]-22:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" stroke="#666" stroke-width="1.5"/>')
        out.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1-x0:.1f}" height="{y1-y0:.1f}" rx="8" fill="#ffffff"'
                   f' fill-opacity="0.92" stroke="{p["color"]}" stroke-width="2"/>')
        out.append(f'<text class="name" x="{x0+10:.1f}" y="{y0+7+fs:.1f}" font-size="{fs}" font-weight="bold"'
                   f' fill="{PALETTE["text"]}">{_esc(p["label"])}</text>')
        if p.get("sub"):
            out.append(f'<text class="minutes" x="{x0+10:.1f}" y="{y0+7+fs*2.25:.1f}" font-size="{fs*0.85:.0f}"'
                       f' fill="{p["color"]}">{_esc(p["sub"])}</text>')
        out.append('</g>')
    out.append('</g></svg>')
    path.write_text("\n".join(out), encoding="utf-8")


def _svg_pin(p: Dict[str, Any]) -> str:
    x, y, c = p["x"], p["y"], p["color"]
    r = 22 if p["is_property"] else 18
    return (f'<g id="pin-{_esc(p["id"])}"><path d="M{x:.1f},{y:.1f} L{x-r*0.6:.1f},{y-r*1.1:.1f} '
            f'A{r},{r} 0 1 1 {x+r*0.6:.1f},{y-r*1.1:.1f} Z" fill="{c}" stroke="#fff" stroke-width="3"/>'
            f'<text x="{x:.1f}" y="{y-r*1.55+r*0.45:.1f}" font-size="{r*1.1:.0f}" font-weight="bold" fill="#fff"'
            f' text-anchor="middle">{_esc(p["num"])}</text></g>')


# ---------------------------------------------------------------- PNG（Pillow）
def render_png(path: Path, base: List[Dict[str, Any]], furn: List[Dict[str, Any]],
               pins: Optional[List[Dict[str, Any]]], *, with_labels: bool,
               palette: Optional[Dict[str, str]] = None) -> Any:
    from PIL import Image, ImageDraw, ImageFont  # noqa: WPS433

    pal = {**PALETTE, **(palette or {})}
    ss = PNG_SCALE * 2  # 2 倍で描いて縮小（線をなめらかに）
    img = Image.new("RGB", (PAGE_W * ss, PAGE_H * ss), pal["paper"])
    dr = ImageDraw.Draw(img, "RGBA")
    fpath, fbold = find_font(False), find_font(True)

    def font(size: float, bold: bool = False) -> Any:
        fp = (fbold if bold else fpath) or fpath
        return ImageFont.truetype(fp, int(size * ss)) if fp else ImageFont.load_default()

    def S(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
        return [(x * ss, y * ss) for x, y in pts]

    def rgba(c: str, op: float = 1.0) -> Tuple[int, int, int, int]:
        c = c.lstrip("#")
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), int(255 * op))

    def text(x: float, y: float, s: str, size: float, anchor: str = "start", fill: str = pal["text"],
             bold: bool = False) -> None:
        anc = {"start": "ls", "middle": "ms", "end": "rs"}[anchor]
        dr.text((x * ss, y * ss), s, font=font(size, bold), fill=rgba(fill), anchor=anc)

    def draw(s: Dict[str, Any]) -> None:
        t = s["t"]
        if t == "poly":
            # 穴は簡略化（外周だけ塗る）
            for r in s["rings"][:1] if len(s["rings"]) == 1 else s["rings"]:
                if len(r) > 2:
                    dr.polygon(S(r), fill=rgba(s["fill"]))
        elif t == "line":
            pts = S(s["pts"])
            if len(pts) < 2:
                return
            w = max(1, int(s["w"] * ss))
            col = rgba(s["c"], s.get("opacity", 1.0))
            if s.get("dash"):
                _dashed(dr, pts, w, col, s["dash"][0] * ss, s["dash"][1] * ss)
            else:
                dr.line(pts, fill=col, width=w, joint="curve")
                r = w / 2
                for x, y in (pts[0], pts[-1]):
                    dr.ellipse((x - r, y - r, x + r, y + r), fill=col)
        elif t == "rect":
            dr.rounded_rectangle((s["x"] * ss, s["y"] * ss, (s["x"] + s["w"]) * ss, (s["y"] + s["h"]) * ss),
                                 radius=6 * ss, fill=rgba(s["fill"], s.get("opacity", 1)))
        elif t == "text":
            text(s["x"], s["y"], s["s"], s["size"], s.get("anchor", "start"))
        elif t == "north":
            x, y = s["x"], s["y"]
            dr.polygon(S([(x, y - 38), (x - 16, y + 14), (x, y + 4), (x + 16, y + 14)]), fill=rgba("#333333"))
            text(x, y + 44, "N", 26, "middle")

    for s in base:
        draw(s)
    for s in furn:
        draw(s)
    if pins:
        for p in pins:
            x, y, c = p["x"], p["y"], p["color"]
            r = 22 if p["is_property"] else 18
            cy = y - r * 1.55
            dr.polygon(S([(x, y), (x - r * 0.75, cy + r * 0.6), (x + r * 0.75, cy + r * 0.6)]), fill=rgba(c))
            dr.ellipse(((x - r) * ss, (cy - r) * ss, (x + r) * ss, (cy + r) * ss), fill=rgba(c),
                       outline=rgba("#ffffff"), width=3 * ss)
            text(x, cy + r * 0.42, p["num"], r * 1.1, "middle", "#ffffff", True)
        if with_labels:
            for p in pins:
                x0, y0, x1, y1 = p["box"]
                fs = p["font"]
                ax, ay = min(max(p["x"], x0), x1), min(max(p["y"] - 22, y0), y1)
                dr.line(S([(p["x"], p["y"] - 22), (ax, ay)]), fill=rgba("#666666"), width=int(1.5 * ss))
                dr.rounded_rectangle((x0 * ss, y0 * ss, x1 * ss, y1 * ss), radius=8 * ss,
                                     fill=rgba("#ffffff", 0.92), outline=rgba(p["color"]), width=2 * ss)
                text(x0 + 10, y0 + 7 + fs, p["label"], fs, bold=True)
                if p.get("sub"):
                    text(x0 + 10, y0 + 7 + fs * 2.25, p["sub"], fs * 0.85, fill=p["color"])
    out = img.resize((PAGE_W * PNG_SCALE, PAGE_H * PNG_SCALE), Image.LANCZOS)
    out.save(path)
    return out


def _dashed(dr: Any, pts: List[Tuple[float, float]], w: int, col: Any, on: float, off: float) -> None:
    pos, draw_on, left = 0.0, True, on
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        seg = math.hypot(x2 - x1, y2 - y1)
        t = 0.0
        while t < seg:
            step = min(left, seg - t)
            if draw_on:
                a = (x1 + (x2 - x1) * t / seg, y1 + (y2 - y1) * t / seg)
                b = (x1 + (x2 - x1) * (t + step) / seg, y1 + (y2 - y1) * (t + step) / seg)
                dr.line([a, b], fill=col, width=w)
            t += step
            left -= step
            if left <= 1e-6:
                draw_on = not draw_on
                left = on if draw_on else off
        pos += seg


# ---------------------------------------------------------------- pptx
def write_pptx(path: Path, base_png: Path, pins: List[Dict[str, Any]]) -> bool:
    try:
        from pptx import Presentation  # type: ignore
        from pptx.dml.color import RGBColor  # type: ignore
        from pptx.enum.shapes import MSO_SHAPE  # type: ignore
        from pptx.util import Emu, Pt  # type: ignore
    except ImportError:
        print("WARN python-pptx がないため map.pptx は作りません", file=sys.stderr)
        return False
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(10692000), Emu(7560000)  # A4 横 297×210mm
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    k = prs.slide_width / PAGE_W
    pic = slide.shapes.add_picture(str(base_png), 0, 0, prs.slide_width, prs.slide_height)
    pic.name = "地図の土台（OSM・文字なし）"

    def rgb(c: str) -> Any:
        return RGBColor.from_string(c.lstrip("#").upper())

    for p in pins:
        r = 22 if p["is_property"] else 18
        cy = p["y"] - r * 1.55
        pin = slide.shapes.add_shape(MSO_SHAPE.OVAL, Emu(int((p["x"] - r) * k)), Emu(int((cy - r) * k)),
                                     Emu(int(2 * r * k)), Emu(int(2 * r * k)))
        pin.name = f"ピン_{p['num']}"
        pin.fill.solid()
        pin.fill.fore_color.rgb = rgb(p["color"])
        pin.line.color.rgb = RGBColor(255, 255, 255)
        tf = pin.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.text = p["num"]
        para = tf.paragraphs[0]
        para.runs[0].font.size = Pt(r * 0.9 * 72 / 150 * 1.2)
        para.runs[0].font.bold = True
        para.runs[0].font.color.rgb = RGBColor(255, 255, 255)
        from pptx.enum.text import PP_ALIGN  # type: ignore
        para.alignment = PP_ALIGN.CENTER
        x0, y0, x1, y1 = p["box"]
        tb = slide.shapes.add_textbox(Emu(int(x0 * k)), Emu(int(y0 * k)), Emu(int((x1 - x0) * k)), Emu(int((y1 - y0) * k)))
        tb.name = f"文字_{p['num']}_{p['label']}"
        tb.fill.solid()
        tb.fill.fore_color.rgb = RGBColor(255, 255, 255)
        tb.line.color.rgb = rgb(p["color"])
        tf = tb.text_frame
        tf.word_wrap = False
        tf.text = p["label"]
        tf.paragraphs[0].runs[0].font.size = Pt(p["font"] * 72 / 150)
        tf.paragraphs[0].runs[0].font.bold = True
        if p.get("sub"):
            para = tf.add_paragraph()
            run = para.add_run()
            run.text = p["sub"]
            run.font.size = Pt(p["font"] * 0.85 * 72 / 150)
            run.font.color.rgb = rgb(p["color"])
    prs.save(str(path))
    return True


# ---------------------------------------------------------------- まとめ
class OsmContext:
    """物件まわりのデータ・道路網・物件からの道のり（パイプラインからも使う）."""

    def __init__(self, lat: float, lng: float, *, pbf: Optional[Path] = None, radius_km: float = 3.0) -> None:
        self.pbf = pbf or Path(os.environ.get("SHUHEN_OSM_PBF") or DEFAULT_PBF)
        self.near = (float(lat), float(lng))
        self.area = load_area(bbox_around(self.near[0], self.near[1], radius_km), self.pbf)
        self.graph = WalkGraph(self.area)
        self.src, self.src_snap = self.graph.nearest(*self.near)
        self.dist, self.prev = self.graph.dijkstra(self.src) if self.src >= 0 else ({}, {})

    def locate(self, place: Dict[str, Any]) -> Dict[str, Any]:
        return resolve_place(self.area, place, self.near)

    def walk(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """row（lat/lng、あれば outline）に walk_m・walk_min・_route を入れる."""
        row["straight_m"] = int(round(haversine_m(self.near[0], self.near[1], row["lat"], row["lng"])))
        outline = row.get("outline")
        to = row.get("walk_to") or {}
        if to.get("lat") is not None and to.get("lng") is not None:
            targets = [(float(to["lat"]), float(to["lng"]))]  # 駅の出入口など、道のりを測る行き先
        elif outline:
            targets = [tuple(t) for t in outline][:: max(1, len(outline) // 60)]
        else:
            targets = [(row["lat"], row["lng"])]
        best = None
        for tp in targets:
            nid, snap = self.graph.nearest(*tp)
            if nid in self.dist and (best is None or self.dist[nid] + snap < best[1]):
                best = (nid, self.dist[nid] + snap)
        if best:
            row["walk_m"] = int(round(best[1] + self.src_snap))
            row["walk_min"] = walk_minutes(row["walk_m"])
            row["_route_end"] = best[0]
        else:
            row["walk_m"] = None
            row["walk_min"] = None
        return row

    def route(self, row: Dict[str, Any]) -> List[Tuple[float, float]]:
        end = row.get("_route_end")
        return self.graph.path(self.prev, end) if end is not None else []


_CTX_CACHE: Dict[Tuple[float, float, float], OsmContext] = {}


def get_context(lat: float, lng: float, radius_km: float = 3.0) -> OsmContext:
    key = (round(float(lat), 5), round(float(lng), 5), radius_km)
    if key not in _CTX_CACHE:
        _CTX_CACHE.clear()  # 物件1件分だけ持つ（メモリ節約）
        _CTX_CACHE[key] = OsmContext(lat, lng, radius_km=radius_km)
    return _CTX_CACHE[key]


def render_layers(ctx: OsmContext, prop_label: str, rows: List[Dict[str, Any]], out_dir: Optional[Path] = None,
                  *, routes: bool = True) -> Dict[str, Any]:
    """rows（ok/lat/lng/num/label/sub）から図を作る。Pillow 画像を返し、out_dir があれば各ファイルも書く."""
    ok_rows = [r for r in rows if r.get("ok") and r.get("lat") is not None]
    proj = Projector([ctx.near] + [(r["lat"], r["lng"]) for r in ok_rows], PAGE_W, PAGE_H)
    rts = [ctx.route(r) for r in ok_rows if routes and r.get("route")]
    base = build_base_shapes(ctx.area, proj, [r for r in rts if r])
    furn = furniture(proj)
    x, y = proj(*ctx.near)
    pins: List[Dict[str, Any]] = [{"id": "P0", "num": "★", "x": x, "y": y, "is_property": True,
                                   "color": PALETTE["pin_prop"], "label": prop_label, "sub": ""}]
    for r in ok_rows:
        x, y = proj(r["lat"], r["lng"])
        if 0 <= x <= PAGE_W and 0 <= y <= PAGE_H:
            pins.append({"id": f"P{r['num']}", "num": str(r["num"]), "x": x, "y": y, "is_property": False,
                         "color": PALETTE["pin"], "label": r.get("label") or r.get("name") or "",
                         "sub": r.get("sub") or ""})
    layout_labels(pins)
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="shuhen_osm_"))
    d = out_dir or tmp
    d.mkdir(parents=True, exist_ok=True)
    imgs = {
        "base": render_png(d / "base.png", base, furn, None, with_labels=False),
        "pins": render_png(d / "pins.png", base, furn, pins, with_labels=False),
        "preview": render_png(d / "preview.png", base, furn, pins, with_labels=True),
    }
    write_svg(d / "map.svg", base, furn, pins)
    has_pptx = write_pptx(d / "map.pptx", d / "base.png", pins)
    files = {"svg": "map.svg", "base_png": "base.png", "pins_png": "pins.png", "preview_png": "preview.png"}
    if has_pptx:
        files["pptx"] = "map.pptx"
    return {"images": imgs, "files": {k: str(d / v) for k, v in files.items()}, "pins": pins, "dir": str(d)}


def build_map(spec: Dict[str, Any], out_dir: Path, *, pbf: Optional[Path] = None, radius_km: float = 3.0) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    name = spec.get("name") or "物件"
    if spec.get("lat") is not None and spec.get("lng") is not None:
        prop = {"lat": float(spec["lat"]), "lng": float(spec["lng"]),
                "source": spec.get("coord_source") or "手入力（出典未記入）"}
    else:
        prop = geocode_address(spec["address"])
        if not prop:
            raise RuntimeError(f"住所の位置が見つかりません: {spec.get('address')}")
    ctx = OsmContext(prop["lat"], prop["lng"], pbf=pbf, radius_km=radius_km)
    rows: List[Dict[str, Any]] = []
    for i, pl in enumerate(spec.get("places") or [], start=1):
        row = ctx.locate(pl)
        row["num"] = str(i)
        if row["ok"]:
            ctx.walk(row)
            row["label"] = row.get("short") or row.get("name")
            row["sub"] = display_minutes(row)
        rows.append(row)
    out = render_layers(ctx, name, rows, out_dir)
    for r in rows:
        r.pop("outline", None)
        r.pop("_route_end", None)
    result = {
        "property": {"name": name, "address": spec.get("address"), **prop, "snap_m": round(ctx.src_snap)},
        "places": rows,
        "rule": "測った値は OSM 道路網の最短の道のり ÷ 80m（1分未満切り上げ）。行き先は walk_to（駅の出入口など）があればそこ、無ければ施設の位置。地図に出す分数は display_min（本人の決定）を優先",
        "data": {"source": "OpenStreetMap（Geofabrik 抽出）", "pbf": ctx.pbf.name,
                 "pbf_mtime": time.strftime("%Y-%m-%d", time.localtime(ctx.pbf.stat().st_mtime)),
                 "license": "ODbL 1.0", "credit": f"{CREDIT} / https://www.openstreetmap.org/copyright"},
        "files": out["files"],
    }
    (out_dir / "points.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "measured.md").write_text(measured_report(result), encoding="utf-8")
    return result


def display_minutes(row: Dict[str, Any]) -> str:
    """地図に出す分数。本人が決めた display_min を優先し、無ければ測った値。show_min=false なら出さない."""
    if row.get("show_min") is False:
        return ""
    shown = row.get("display_min", row.get("min_override"))
    if shown not in (None, ""):
        shown = str(shown).strip()
        return f"徒歩{shown}分" if shown.isdigit() else shown
    return f"徒歩{row['walk_min']}分" if row.get("walk_min") else ""


def measured_report(result: Dict[str, Any]) -> str:
    """測った値（参考）と地図に出す分数を並べた表。地図には出さない."""
    p = result["property"]
    lines = [
        "# 周辺MAP 測った値（参考）",
        "",
        f"- 物件の位置: {p['lat']:.6f}, {p['lng']:.6f}（{p.get('source', '')}）",
        f"- {result['rule']}",
        f"- データ: {result['data']['source']} {result['data']['pbf']}（{result['data']['pbf_mtime']}）",
        "",
        "| # | 施設 | 地図に出す | 測った道のり | 測った分数 | 位置の出典 | 道のりの行き先 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in result["places"]:
        if not r.get("ok"):
            lines.append(f"| {r['num']} | {r.get('name')} | （載せない） | － | － | 位置が見つからない | － |")
            continue
        to = r.get("walk_to") or {}
        lines.append(
            f"| {r['num']} | {r.get('name')} | {r.get('sub') or '名前だけ'} | {r.get('walk_m')}m | "
            f"{('徒歩' + str(r['walk_min']) + '分') if r.get('walk_min') else '－'} | "
            f"{r.get('source', '')} {r.get('matched', '')} | {to.get('ref') or 'ピンの位置'} |")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="周辺MAP（OpenStreetMap 版）を作る")
    ap.add_argument("--spec", help="spec.json（name, address, places）")
    ap.add_argument("--name")
    ap.add_argument("--address")
    ap.add_argument("--place", action="append", default=[], help="施設名（複数可）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pbf", help="Geofabrik の .osm.pbf（既定 ~/.cache/shuhen_osm/chubu-latest.osm.pbf）")
    ap.add_argument("--radius-km", type=float, default=3.0)
    a = ap.parse_args(argv)
    if a.spec:
        spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    else:
        if not a.address:
            ap.error("--spec か --address が必要")
        spec = {"name": a.name or "物件", "address": a.address, "places": [{"name": p} for p in a.place]}
    res = build_map(spec, Path(a.out), pbf=Path(a.pbf) if a.pbf else None, radius_km=a.radius_km)
    for r in res["places"]:
        state = f"道のり{r.get('walk_m')}m 徒歩{r.get('walk_min')}分" if r.get("ok") else "位置が見つからない"
        print(f"{r['num']:>2} {r.get('name')}: {state}（{r.get('source', '')} {r.get('matched', '')}）")
    print("出力:", res["files"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

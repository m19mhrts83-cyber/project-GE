#!/usr/bin/env python3
"""周辺MAP v2: OpenStreetMap の白地図（下地）＋ 施設表 → 文字を直せる pptx。

役割の分け方（2026-12-03 方針）
- OpenStreetMap は下地の地図だけ。地名・道路名・店名などの文字は一切描かない白地図
  （道路の太さは道の種類で変える・線路・川や池・緑地）。右下ではなく左下に出典を入れる。
- おすすめの場所は人が調べて決める（Step1.1 洗い出し／Step1.2 実在検証。Google マップ・食べログ可）。
  その結果を「施設表」（facilities.json）に書く。座標は lat/lng（Google マップから貼ってよい）か
  address（国土地理院の住所検索で位置にする）。
- AI に地図・店名・分数を作らせない。施設表に無い店は描かない。

出力（--out のフォルダ）
- base.png      白地図の下地（A4 横・300dpi、セピア系、文字なし、出典入り）
- base_meta.json  下地の投影（ピン確認ページ・再計算用）
- pins.html     ピン確認ページ（ローカルで開く。ドラッグで位置を直し pins.json を保存）
- map.pptx      下地の上に、ピン・アイコン・名前・吹き出し・Access・タイトル・エリアの一言を
                すべて PowerPoint の図形と文字で置いたもの（後から直せる）
- preview.png   確認用（pptx と同じ配置を Pillow で描いたもの。字体は手元のもの）
- layout.json   置いた位置の記録

pins.json（ピン確認ページで保存したもの）を --out に置くと、施設表の位置より優先する。

使い方:
  python scripts/shuhen_map_v2.py --facilities facilities.json --out 出力フォルダ

施設表の書き方は docs（215_kamiooya/.../AI×周辺MAP/26_周辺MAP_v2_白地図とpptx_20261203.md）を参照。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shuhen_osm_map as osm  # noqa: E402

PAGE_W, PAGE_H = osm.PAGE_W, osm.PAGE_H  # 150dpi 相当の A4 横（PNG は 2 倍）
ICON_DIR = Path(__file__).resolve().parent / "shuhen_assets" / "icons"
EMU_PER_PX = 914400 / 150

# 手本（Canva 版）に合わせたセピア／ベージュの白地図
SEPIA = {
    "paper": "#efe6d7",
    "green": "#e2e1c8",
    "wood": "#dcdcc0",
    "water": "#cddadb",
    "water_line": "#bdd0d2",
    "road_casing": "#d9c9b1",
    "road": "#fbf7ef",
    "road_major": "#f7eee0",
    "rail_dark": "#a39381",
    "rail_light": "#f4ede2",
    "text": "#7a6a58",
}

CATEGORIES = ("station", "bus", "supermarket", "convenience", "cafe", "bakery", "park", "mall", "property",
              "drugstore", "hospital", "school", "post", "restaurant", "people", "other")
CATEGORY_ALIASES = {
    "駅": "station", "バス": "bus", "バス停": "bus", "スーパー": "supermarket", "コンビニ": "convenience",
    "カフェ": "cafe", "喫茶": "cafe", "パン": "bakery", "ベーカリー": "bakery", "公園": "park",
    "商業施設": "mall", "ショッピングモール": "mall", "モール": "mall", "物件": "property",
    "ドラッグストア": "drugstore", "薬局": "drugstore", "病院": "hospital", "クリニック": "hospital",
    "学校": "school", "保育園": "school", "幼稚園": "school", "郵便局": "post", "役所": "post",
    "飲食": "restaurant", "レストラン": "restaurant", "人物": "people",
}

COL = {
    "pin": "#2f5fd0",
    "prop": "#c8601f",
    "panel": "#b8a99a",
    "line": "#1a1a1a",
    "copy": "#c8601f",
    "text": "#222222",
}


# ---------------------------------------------------------------- 施設表
def load_json(path: Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def norm_category(c: Optional[str]) -> str:
    c = (c or "").strip()
    if c in CATEGORIES:
        return c
    return CATEGORY_ALIASES.get(c, "other")


def resolve_facilities(fac: Dict[str, Any], pins: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """施設表の位置を決める。pins.json → lat/lng → address（国土地理院）の順。見つからない施設は外して記録."""
    pins = pins or {}
    prop = dict(fac["property"])
    if "property" in pins:
        prop.update({"lat": pins["property"]["lat"], "lng": pins["property"]["lng"], "pos_from": "pins.json"})
    elif prop.get("lat") is None and prop.get("address"):
        g = osm.geocode_address(prop["address"])
        if g:
            prop.update({"lat": g["lat"], "lng": g["lng"], "pos_from": g.get("source", "住所検索")})
    if prop.get("lat") is None:
        raise SystemExit("物件の位置が決まらない（property に lat/lng か address を書く）")
    places, skipped = [], []
    for i, p in enumerate(fac.get("places", []), 1):
        p = dict(p)
        p.setdefault("id", f"p{i}")
        p["category"] = norm_category(p.get("category"))
        if p["id"] in pins:
            p["lat"], p["lng"], p["pos_from"] = pins[p["id"]]["lat"], pins[p["id"]]["lng"], "pins.json"
        elif p.get("lat") is not None and p.get("lng") is not None:
            p["pos_from"] = "施設表の lat/lng"
        elif p.get("address"):
            g = osm.geocode_address(p["address"])
            if g:
                p["lat"], p["lng"], p["pos_from"] = g["lat"], g["lng"], g.get("source", "住所検索")
        if p.get("lat") is None or p.get("lng") is None:
            skipped.append({"id": p["id"], "name": p.get("name"), "reason": "位置が決まらない"})
            continue
        p["lat"], p["lng"] = float(p["lat"]), float(p["lng"])
        places.append(p)
    return {"property": prop, "places": places, "skipped": skipped}


# ---------------------------------------------------------------- 投影（点を決めた枠に収める）
class FitProjector(osm.Projector):
    """点が全部 rect（ページに対する割合 x0,y0,x1,y1）に入るように縮尺と中心を決める."""

    def __init__(self, pts: List[Tuple[float, float]], w: int, h: int,
                 rect: Tuple[float, float, float, float] = (0.08, 0.10, 0.70, 0.90),
                 min_span_m: float = 900.0) -> None:
        xs = [self._x(lng) for _, lng in pts]
        ys = [self._y(lat) for lat, _ in pts]
        lat0 = sum(p[0] for p in pts) / len(pts)
        m_per_unit = 6378137 * math.cos(math.radians(lat0))
        x0, y0, x1, y1 = rect
        span_x = max(max(xs) - min(xs), min_span_m / m_per_unit)
        span_y = max(max(ys) - min(ys), min_span_m / m_per_unit * h / w)
        self.k = min(w * (x1 - x0) / span_x, h * (y1 - y0) / span_y)
        self.cx, self.cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        self.w, self.h = w, h
        self.ox, self.oy = w * (x0 + x1) / 2, h * (y0 + y1) / 2
        self.m_per_px = m_per_unit / self.k

    def __call__(self, lat: float, lng: float) -> Tuple[float, float]:
        return ((self._x(lng) - self.cx) * self.k + self.ox, -(self._y(lat) - self.cy) * self.k + self.oy)

    def inverse(self, px: float, py: float) -> Tuple[float, float]:
        lng = math.degrees((px - self.ox) / self.k + self.cx)
        lat = math.degrees(2 * math.atan(math.exp(-(py - self.oy) / self.k + self.cy)) - math.pi / 2)
        return lat, lng

    def latlng_bbox(self, pad_px: float = 0) -> Tuple[float, float, float, float]:
        la1, lo1 = self.inverse(-pad_px, self.h + pad_px)
        la2, lo2 = self.inverse(self.w + pad_px, -pad_px)
        return (la1, lo1, la2, lo2)

    def meta(self) -> Dict[str, Any]:
        return {"k": self.k, "cx": self.cx, "cy": self.cy, "w": self.w, "h": self.h, "ox": self.ox, "oy": self.oy,
                "png_scale": osm.PNG_SCALE, "m_per_px": self.m_per_px}


def credit_furniture() -> List[Dict[str, Any]]:
    """白地図に入れるのは出典だけ（縮尺・方位・文字は入れない）."""
    s = f"地図データ {osm.CREDIT}  {osm.CREDIT_URL}"
    return [
        {"t": "rect", "x": 14, "y": PAGE_H - 40, "w": 520, "h": 32, "fill": "#ffffff", "opacity": 0.7},
        {"t": "text", "x": 24, "y": PAGE_H - 17, "s": s, "size": 17, "anchor": "start", "id": "credit"},
    ]


CREDIT_BOX = (10, PAGE_H - 44, 540, PAGE_H)


def build_base(prop: Dict[str, Any], places: List[Dict[str, Any]], out: Path,
               *, pbf: Optional[Path] = None) -> FitProjector:
    pts = [(prop["lat"], prop["lng"])] + [(p["lat"], p["lng"]) for p in places]
    proj = FitProjector(pts, PAGE_W, PAGE_H)
    la1, lo1, la2, lo2 = proj.latlng_bbox(pad_px=40)
    need_km = max(osm.haversine_m(prop["lat"], prop["lng"], la, lo) for la, lo in
                  ((la1, lo1), (la1, lo2), (la2, lo1), (la2, lo2))) / 1000
    radius = 3.0 if need_km <= 3.0 else math.ceil(need_km * 2) / 2
    area = osm.load_area(osm.bbox_around(prop["lat"], prop["lng"], radius),
                         Path(pbf or os.environ.get("SHUHEN_OSM_PBF") or osm.DEFAULT_PBF))
    shapes = osm.build_base_shapes(area, proj, [], palette=SEPIA)
    osm.render_png(out / "base.png", shapes, credit_furniture(), None, with_labels=False, palette=SEPIA)
    (out / "base_meta.json").write_text(json.dumps({"projection": proj.meta(), "data": {
        "source": "OpenStreetMap（Geofabrik 抽出・手元で描画）", "license": "ODbL 1.0",
        "credit": f"{osm.CREDIT} / https://www.{osm.CREDIT_URL}"}}, ensure_ascii=False, indent=1), encoding="utf-8")
    return proj


# ---------------------------------------------------------------- 置き場所
Box = Tuple[float, float, float, float]


def text_w(s: str, fs: float) -> float:
    return sum(fs * (0.56 if ord(ch) < 0x2E80 else 1.0) for ch in s)


NO_LINE_HEAD = "。、，．・ーぁぃぅぇぉゃゅょっゎァィゥェォャュョッヮ」）!?！？"


def wrap_comment(s: str, width: int = 10) -> List[str]:
    """吹き出しの一言を折り返す。句点で区切り、各文を同じくらいの長さの行に分ける（行頭に句読点を置かない）."""
    out: List[str] = []
    for part in [x.strip() for x in s.replace("。", "。\n").split("\n") if x.strip()]:
        n = max(1, math.ceil(len(part) / width))
        size = math.ceil(len(part) / n)
        chunks = [part[i:i + size] for i in range(0, len(part), size)]
        fixed: List[str] = []
        for c in chunks:
            while fixed and c and c[0] in NO_LINE_HEAD:
                fixed[-1] += c[0]
                c = c[1:]
            if c:
                fixed.append(c)
        out.extend(fixed)
    return out


BUBBLE_FS = 21


def bubble_size(lines: List[str], fs: float) -> Tuple[float, float]:
    """吹き出し（楕円）の大きさ。文字の四角が楕円に収まるくらい（行は段落で分けて折り返さない）."""
    return (max(text_w(s, fs) for s in lines) * 1.3 + 44, len(lines) * fs * 1.4 * 1.3 + 40)


def overlap(a: Box, b: Box) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def out_of_page(b: Box, m: float = 8) -> float:
    return max(0, m - b[0]) + max(0, m - b[1]) + max(0, b[2] - (PAGE_W - m)) + max(0, b[3] - (PAGE_H - m))


def centered(cx: float, cy: float, w: float, h: float) -> Box:
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def union(a: Box, b: Box) -> Box:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def seg_hits_box(p: Tuple[float, float], q: Tuple[float, float], b: Box, pad: float = 0) -> bool:
    """線分 p→q が箱 b（pad だけ広げる）を通るか（Liang–Barsky）."""
    x0, y0, x1, y1 = b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad
    dx, dy = q[0] - p[0], q[1] - p[1]
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, p[0] - x0), (dx, x1 - p[0]), (-dy, p[1] - y0), (dy, y1 - p[1])):
        if pp == 0:
            if qq < 0:
                return False
            continue
        t = qq / pp
        if pp < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


class Layout:
    def __init__(self) -> None:
        self.obstacles: List[Tuple[Box, float]] = []
        self.segments: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []  # ピンの軸（またがせない）

    def add(self, b: Box, weight: float = 1.0) -> None:
        self.obstacles.append((b, weight))

    def cost(self, b: Box, skip: Optional[List[Box]] = None) -> float:
        c = out_of_page(b) * 5000
        for o, wt in self.obstacles:
            if skip and o in skip:
                continue
            c += overlap(b, o) * wt
        for p_, q_ in self.segments:
            if seg_hits_box(p_, q_, b, 2):
                c += 30000
        return c

    def best(self, cands: List[Tuple[Box, float]]) -> Box:
        return min(cands, key=lambda bc: self.cost(bc[0]) + bc[1])[0]


# ---------------------------------------------------------------- 素材（アイコン・イラスト）
# 素材集のカテゴリのフォルダ名（日本語）。素材集の場所はリポに書かない（--assets／SHUHEN_ASSETS_DIR／施設表の assets_dir）
# 既定の見た目（2026-12-04 松野さん決定: 案A＝いらすとや＋手描き風の吹き出し）
DEFAULT_ICON_SET = "irasutoya"
DEFAULT_BUBBLE = "hand"

ASSET_DIRS = {
    "station": "駅", "bus": "バス", "supermarket": "スーパー", "convenience": "コンビニ", "cafe": "カフェ",
    "bakery": "パン屋", "park": "公園", "mall": "商業施設", "property": "物件", "people": "人物",
    "drugstore": "ドラッグストア", "hospital": "病院", "school": "学校・保育園", "post": "郵便局・役所",
    "restaurant": "飲食",
}
IMG_EXT = (".png", ".PNG", ".jpg", ".jpeg", ".webp")


def find_asset(category: str, assets_dir: Optional[Path], icon_set: Optional[str] = None,
               *, allow_builtin: bool = True) -> Tuple[Optional[Path], str]:
    """カテゴリの素材を探す。素材集（カテゴリのフォルダ、icon_set はファイル名の頭）→ 同梱の代わりアイコン.

    戻り値は (パス, 種類)。種類は "asset"（素材集のイラスト）か "builtin"（同梱の丸アイコン）."""
    if assets_dir and icon_set != "builtin":
        files: List[Path] = []
        for d in (assets_dir / ASSET_DIRS.get(category, category), assets_dir / category):
            if d.is_dir():
                files += sorted(p for p in d.iterdir() if p.suffix in IMG_EXT and not p.name.startswith("."))
        for ext in IMG_EXT:  # 古い置き方: <フォルダ>/<カテゴリ>.png
            if (assets_dir / f"{category}{ext}").exists():
                files.append(assets_dir / f"{category}{ext}")
        if icon_set:
            picked = [p for p in files if p.name.startswith(icon_set + "_")]
            files = picked or ([] if allow_builtin else files)
        if files:
            return files[0], "asset"
    if not allow_builtin:
        return None, ""
    for name in (category, "other"):
        p = ICON_DIR / f"{name}.png"
        if p.exists():
            return p, "builtin"
    return None, ""


def category_color(category: str) -> str:
    try:
        import shuhen_icons_build as ib  # noqa: WPS433
        return ib.CATEGORY_ICONS.get(category, ib.CATEGORY_ICONS["other"])[1]
    except Exception:  # noqa: BLE001
        return COL["pin"]


def fit_box(path: Path, box: Box, *, bottom: bool = True) -> Box:
    """画像の縦横比を保って box に収めた位置（bottom=True なら下寄せ）."""
    from PIL import Image  # noqa: WPS433
    with Image.open(path) as im:  # 寸法だけ読む。ファイルはすぐ閉じる
        w0, h0 = im.size
    bw, bh = box[2] - box[0], box[3] - box[1]
    k = min(bw / w0, bh / h0)
    w, h = w0 * k, h0 * k
    x = box[0] + (bw - w) / 2
    y = box[3] - h if bottom else box[1] + (bh - h) / 2
    return (x, y, x + w, y + h)


# ---------------------------------------------------------------- 置き場所
def plan_layout(fac: Dict[str, Any], prop: Dict[str, Any], places: List[Dict[str, Any]],
                proj: FitProjector, decor_sizes: List[Tuple[float, float]],
                markers: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """全部の置き場所を決める（ページ座標 150dpi px）。

    1. ピン（施設の位置）は動かさない。アイコンはピンと一体（ピンの真上。混んでいる所だけ軸を斜めに伸ばす）
    2. 名前はアイコンのすぐ横か下
    3. 吹き出しはアイコンの近く。しっぽは短く、ほかのピン・アイコンの上を通らない
    markers: {id: {"style": "circle"|"above", "size": px}}（無ければ丸アイコン）
    """
    markers = markers or {}
    L = Layout()
    L.add(CREDIT_BOX, 200)  # 出典は隠さない
    pins = []
    px, py = proj(prop["lat"], prop["lng"])
    pins.append({"id": "property", "x": px, "y": py, "is_property": True})
    for p in places:
        x, y = proj(p["lat"], p["lng"])
        pins.append({"id": p["id"], "x": x, "y": y, "is_property": False})
    point_boxes = [(pn["x"] - 12, pn["y"] - 12, pn["x"] + 12, pn["y"] + 8) for pn in pins]
    for b in point_boxes:
        L.add(b, 12)

    def marker_size(pid: str) -> Tuple[float, float]:
        mk = markers.get(pid) or {}
        size = float(mk.get("size") or (96 if pid == "property" else 80))
        return size, (16 if (mk.get("style") or "circle") == "circle" else 20)

    # アイコンの既定の場所（ピンの真上）を先に取っておく（タイトル・Access がそこを避けるように）
    default_box: Dict[str, Box] = {}
    for pn in pins:
        size, stem0 = marker_size(pn["id"])
        default_box[pn["id"]] = (pn["x"] - size / 2, pn["y"] - stem0 - size, pn["x"] + size / 2, pn["y"] - stem0)
        L.add(default_box[pn["id"]], 6)

    # タイトル・エリアの一言・Access・飾り（家族）: 候補の中でピンと重ならない所
    title_w, title_h = 560, 250
    copy_lines = [s for s in (fac.get("area_copy") or "").split("\n") if s]
    copy_fs = 27
    copy_w = max([text_w(s, copy_fs) for s in copy_lines] + [0]) + 30
    copy_h = len(copy_lines) * copy_fs * 1.45 + 16
    acc = fac.get("access") or []
    acc_fs = 25
    acc_w = max([text_w(f"{a['line']}　{a.get('min') or ''}", acc_fs) for a in acc] + [300]) + 110
    acc_h = 96 + len(acc) * acc_fs * 1.55 + 34
    fixed: Dict[str, Any] = {}
    cands = []
    for (tx, ty) in ((PAGE_W - 30 - title_w, 28), (30, 28)):
        tb = (tx, ty, tx + title_w, ty + title_h)
        cb = centered(tx + title_w / 2, ty + title_h + 18 + copy_h / 2, copy_w, copy_h)
        cands.append(((tb, cb), 0 if tx > PAGE_W / 2 else 2000))
    (tb, cb) = min(cands, key=lambda c: L.cost(c[0][0]) + L.cost(c[0][1]) + c[1])[0]
    fixed["title"], fixed["copy"] = tb, cb
    L.add(tb, 15)
    L.add(cb, 15)
    decor_boxes, decor_bubbles = [], []
    for i, (dw, dh) in enumerate(decor_sizes):
        db = (PAGE_W - 20 - dw, PAGE_H - dh, PAGE_W - 20, PAGE_H)
        decor_boxes.append(db)
        L.add(db, 4)
        dec = (fac.get("decor") or [])[i] if i < len(fac.get("decor") or []) else {}
        if dec.get("comment"):
            rows = wrap_comment(dec["comment"], 9)
            bw, bh = bubble_size(rows, BUBBLE_FS)
            bb = (db[2] - 10 - bw, db[1] - bh - 30, db[2] - 10, db[1] - 30)
            decor_bubbles.append({"box": bb, "lines": rows, "fs": BUBBLE_FS,
                                  "tip": (db[0] + (db[2] - db[0]) * 0.55, db[1] + 20)})
            L.add(bb, 4)
        else:
            decor_bubbles.append(None)
    fixed["decor"] = decor_boxes
    fixed["decor_bubbles"] = decor_bubbles
    acc_cands = []
    for fy in (0.40, 0.55, 0.25, 0.70, 0.48, 0.62):
        y0 = PAGE_H * fy
        acc_cands.append(((24, y0, 24 + acc_w, y0 + acc_h), abs(fy - 0.45) * 1000))
        # 右側（地図の空いている方）も候補にする
        acc_cands.append(((PAGE_W - 24 - acc_w, y0, PAGE_W - 24, y0 + acc_h), 1500 + abs(fy - 0.45) * 1000))
    y0 = PAGE_H - 30 - acc_h
    acc_cands.append(((24, y0, 24 + acc_w, y0 + acc_h), 1200))
    acc_cands.append(((PAGE_W / 2 - acc_w / 2, y0, PAGE_W / 2 + acc_w / 2, y0 + acc_h), 1800))
    fixed["access"] = L.best(acc_cands) if acc else None
    if fixed["access"]:
        L.add(fixed["access"], 15)

    # 1. アイコン（ピンと一体）: 既定はピンの真上。重なる時だけ軸を斜め・長めにする
    items = [{"id": "property", "name": prop.get("name") or "", "min": None, "pin": pins[0]}]
    items += [{"id": p["id"], "name": p.get("name") or "", "min": p.get("min"), "pin": pn}
              for p, pn in zip(places, pins[1:])]
    order = sorted(items, key=lambda it: (it["id"] != "property",
                                          -sum(1 for o in pins if math.hypot(o["x"] - it["pin"]["x"],
                                                                             o["y"] - it["pin"]["y"]) < 150)))
    bodies: Dict[str, Box] = {}
    for it in order:
        pn = it["pin"]
        size, stem0 = marker_size(it["id"])
        own = [point_boxes[pins.index(pn)], default_box[it["id"]]]
        cands = []
        for extra in (0, 40, 85, 130):
            for deg in ((-90,) if extra == 0 else (-90, -60, -120, -35, -145, -10, -170, 20, 160, 90)):
                r = stem0 + size / 2 + extra
                a = math.radians(deg)
                c = (pn["x"] + r * math.cos(a), pn["y"] + r * math.sin(a))
                box = centered(c[0], c[1], size, size)
                # 真上から離すほど不利（混んでいて重なる時だけずらす）
                cands.append((box, extra * 500 + abs(deg + 90) * 40 + (6000 if deg == 90 else 0)))
        best = min(cands, key=lambda bc: L.cost(bc[0], skip=own) + bc[1])[0]
        bodies[it["id"]] = best
        L.add(best, 10)
        bx_, by_ = (best[0] + best[2]) / 2, (best[1] + best[3]) / 2
        if abs(bx_ - pn["x"]) > 1:  # ずらした時は軸を引くので、ほかの物がまたがないようにする
            L.segments.append(((pn["x"], pn["y"]), (bx_, by_)))

    # 既定の場所の取り置きは、実際のアイコンが決まったら外す
    L.obstacles = [(o, wt) for o, wt in L.obstacles if o not in default_box.values() or o in bodies.values()]

    # 2. 名前: アイコンのすぐ横か下
    lab_fs = 22
    clusters: Dict[str, Dict[str, Any]] = {}
    label_cands: Dict[str, List[Tuple[Box, float]]] = {}
    for it in items:
        body = bodies[it["id"]]
        lines = [it["name"]] + ([it["min"]] if it["min"] else [])
        lw = max(text_w(s, lab_fs) for s in lines) + 40
        lh = lab_fs * 1.35 * len(lines) + 14
        bx, by = (body[0] + body[2]) / 2, (body[1] + body[3]) / 2
        cands = [
            (centered(body[2] + 6 + lw / 2, by, lw, lh), 0),
            (centered(body[0] - 6 - lw / 2, by, lw, lh), 10),
            (centered(bx, body[3] + 6 + lh / 2, lw, lh), 30),
            (centered(bx, body[1] - 6 - lh / 2, lw, lh), 40),
            (centered(body[2] + 6 + lw / 2, body[3] - lh / 2, lw, lh), 20),
            (centered(body[0] - 6 - lw / 2, body[3] - lh / 2, lw, lh), 25),
            (centered(body[2] + 6 + lw / 2, body[1] + lh / 2, lw, lh), 20),
            (centered(body[0] - 6 - lw / 2, body[1] + lh / 2, lw, lh), 25),
        ]
        lb = L.best(cands)
        L.add(lb, 40)  # 名前は吹き出しで隠さない
        label_cands[it["id"]] = cands
        clusters[it["id"]] = {"box": union(body, lb), "icon": body, "label": lb, "label_lines": lines,
                              "label_fs": lab_fs, "pin": it["pin"]}

    # 3. 吹き出し: 一言のある施設だけ。アイコンの近くで、しっぽがほかのピン・アイコンをまたがない所
    others_for: Dict[str, List[Box]] = {}
    for it in items:
        others_for[it["id"]] = [bodies[o["id"]] for o in items if o["id"] != it["id"]] + \
                               [clusters[o["id"]]["label"] for o in items if o["id"] != it["id"]] + \
                               [b for b, pn in zip(point_boxes, pins) if pn["id"] != it["id"]]
    # 候補はほかの吹き出しに関係なく先に作り、置く順番を何通りか試して重なりの合計が少ない並べ方にする
    bub_cands: Dict[str, Tuple[List[Tuple[Box, float]], List[str]]] = {}
    for p in places:
        if not p.get("comment"):
            continue
        lines = wrap_comment(p["comment"])
        bw, bh = bubble_size(lines, BUBBLE_FS)
        grp = clusters[p["id"]]["box"]
        target = bodies[p["id"]]
        tx_, ty_ = (target[0] + target[2]) / 2, (target[1] + target[3]) / 2
        cands = []
        rx = (target[2] - target[0]) / 2 + bw / 2 + TAIL_HARD
        ry = (target[3] - target[1]) / 2 + bh / 2 + TAIL_HARD
        step = 20
        for ix in range(-int(rx // step), int(rx // step) + 1):
            for iy in range(-int(ry // step), int(ry // step) + 1):
                box = centered(tx_ + ix * step, ty_ + iy * step, bw, bh)
                if overlap(box, grp) > 0:
                    continue
                tip, base = tail_tip(box, target, max_len=TAIL_HARD, with_base=True)
                tl = math.hypot(tip[0] - base[0], tip[1] - base[1])
                if tl > TAIL_HARD + 1 or _gap(box, target, tip) > 10:
                    continue  # しっぽが届かない
                pen = tl * 30
                if tl > TAIL_MAX:
                    pen += (tl - TAIL_MAX) * 150  # 短いほどよい。ほかと重なる時だけ少し伸ばす
                if any(seg_hits_box(base, tip, ob, 4) for ob in others_for[p["id"]]):
                    pen += 1e6  # しっぽがほかのピン・アイコン・名前をまたぐ
                cands.append((box, pen))
        if not cands:  # どこにも届かない時（念のため）は右上に置く
            cands.append((centered(target[2] + bw / 2 + 20, target[1] - bh / 2, bw, bh), 0))
        bub_cands[p["id"]] = (cands, lines)

    def place_bubbles(order: List[str]) -> Tuple[float, Dict[str, Box]]:
        saved = list(L.obstacles)
        total, chosen = 0.0, {}
        for pid in order:
            cands = bub_cands[pid][0]
            bb, pen = min(cands, key=lambda bc: L.cost(bc[0]) + bc[1])
            total += L.cost(bb) + pen
            chosen[pid] = bb
            L.add(bb, 20)
        L.obstacles = saved
        return total, chosen

    ids = list(bub_cands)
    def crowd(pid: str) -> int:
        b = bodies[pid]
        return sum(1 for o in bodies.values() if overlap(centered((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, 500, 500), o) > 0)
    orders = [ids, sorted(ids, key=lambda i: -crowd(i))]
    if len(ids) <= 6:
        import itertools  # noqa: WPS433
        orders = [list(o) for o in itertools.permutations(ids)]
    best_total, best_chosen = min((place_bubbles(o) for o in orders), key=lambda tc: tc[0])
    bubbles: Dict[str, Dict[str, Any]] = {}
    for pid in ids:
        L.add(best_chosen[pid], 20)
        bubbles[pid] = {"box": best_chosen[pid], "lines": bub_cands[pid][1], "fs": BUBBLE_FS, "target": bodies[pid]}
    # 4. 吹き出し（しっぽを含む）が名前に掛かった時は、名前のほうをほかの候補へ動かす
    for b in bubbles.values():
        tip, base = tail_tip(b["box"], b["target"], TAIL_HARD, with_base=True)
        L.segments.append((base, tip))
    for pid, cl in clusters.items():
        lb = cl["label"]
        if not any(overlap(lb, b["box"]) > 0 for b in bubbles.values()) and \
                not any(seg_hits_box(p_, q_, lb, 2) for p_, q_ in L.segments):
            continue
        L.obstacles = [(o, wt) for o, wt in L.obstacles if o is not lb]
        nb = L.best(label_cands[pid])
        L.add(nb, 40)
        cl["label"] = nb
        cl["box"] = union(cl["icon"], nb)
    if os.environ.get("SHUHEN_DEBUG"):
        print("bubbles total", round(best_total), {k: [round(v) for v in b] for k, b in best_chosen.items()})
    return {"pins": pins, "clusters": clusters, "bubbles": bubbles, "fixed": fixed,
            "copy_lines": copy_lines, "copy_fs": copy_fs, "acc_fs": acc_fs}


TAIL_MAX = 80    # ふつうのしっぽの長さの上限
TAIL_HARD = 130  # 混んでいて重なる時だけ、ここまで伸ばしてよい


def _gap(bubble: Box, target: Box, tip: Tuple[float, float]) -> float:
    """しっぽの先から target の箱までの距離（0 なら届いている）."""
    dx = max(target[0] - tip[0], 0, tip[0] - target[2])
    dy = max(target[1] - tip[1], 0, tip[1] - target[3])
    return math.hypot(dx, dy)


def tail_tip(bubble: Box, target: Box, max_len: float = TAIL_MAX, *, with_base: bool = False) -> Any:
    """吹き出しのしっぽの先: 楕円の縁から target の方へ、target の縁の少し手前まで（max_len まで）."""
    bx, by = (bubble[0] + bubble[2]) / 2, (bubble[1] + bubble[3]) / 2
    tx, ty = (target[0] + target[2]) / 2, (target[1] + target[3]) / 2
    dx, dy = tx - bx, ty - by
    dist = math.hypot(dx, dy) or 1.0
    ux, uy = dx / dist, dy / dist
    a, b = (bubble[2] - bubble[0]) / 2, (bubble[3] - bubble[1]) / 2
    edge = 1 / math.sqrt((ux / a) ** 2 + (uy / b) ** 2)  # 楕円の縁までの長さ
    hw, hh = (target[2] - target[0]) / 2 * 0.8, (target[3] - target[1]) / 2 * 0.8
    t_edge = min(hw / abs(ux) if ux else 1e9, hh / abs(uy) if uy else 1e9)
    reach = dist - t_edge
    length = max(edge + 16, min(reach, edge + max_len))
    tip = (bx + ux * length, by + uy * length)
    if with_base:
        return tip, (bx + ux * edge, by + uy * edge)
    return tip


# ---------------------------------------------------------------- 手描き風の吹き出し（画像）
def hand_bubble_png(path: Path, box: Box, tip: Tuple[float, float], *, seed: int = 0, scale: int = 2) -> Box:
    """手描き風（太くゆらいだ黒い枠）の吹き出しを PNG に描く。プログラムで描く（AI ではない）.

    戻り値は画像を置く箱（しっぽを含む・ページ座標）。文字は pptx の別の文字枠で載せる."""
    from PIL import Image, ImageDraw  # noqa: WPS433
    import random  # noqa: WPS433

    rnd = random.Random(seed)
    pad = 14
    frame = (min(box[0], tip[0]) - pad, min(box[1], tip[1]) - pad, max(box[2], tip[0]) + pad, max(box[3], tip[1]) + pad)
    W, H = int((frame[2] - frame[0]) * scale), int((frame[3] - frame[1]) * scale)
    cx, cy = ((box[0] + box[2]) / 2 - frame[0]) * scale, ((box[1] + box[3]) / 2 - frame[1]) * scale
    a, b = (box[2] - box[0]) / 2 * scale, (box[3] - box[1]) / 2 * scale
    tx, ty = (tip[0] - frame[0]) * scale, (tip[1] - frame[1]) * scale
    ang_tip = math.atan2((ty - cy) / b, (tx - cx) / a)
    ph = [rnd.uniform(0, 6.28) for _ in range(3)]
    amp = min(a, b) * 0.035
    pts = []
    n = 160
    half = 0.17
    for i in range(n):
        t = -math.pi + 2 * math.pi * i / n
        d = (t - ang_tip + math.pi) % (2 * math.pi) - math.pi
        if abs(d) < half:
            if not any(p == "tip" for p in pts):
                pts.append("tip")
            continue
        r = 1 + (amp / min(a, b)) * (math.sin(3 * t + ph[0]) + 0.6 * math.sin(5 * t + ph[1]) + 0.3 * math.sin(9 * t + ph[2]))
        pts.append((cx + a * r * math.cos(t), cy + b * r * math.sin(t)))
    poly = []
    for p in pts:
        if p == "tip":
            poly.append((tx, ty))
        else:
            poly.append(p)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.polygon(poly, fill=(255, 255, 255, 255))
    lw = int(5.5 * scale)
    closed = poly + [poly[0]]
    dr.line(closed, fill=(20, 20, 20, 255), width=lw, joint="curve")
    jit = [(x + rnd.uniform(-1.2, 1.2) * scale, y + rnd.uniform(-1.2, 1.2) * scale) for x, y in closed]
    dr.line(jit, fill=(20, 20, 20, 255), width=max(1, lw // 2), joint="curve")
    img.save(path)
    return frame


# ---------------------------------------------------------------- 字体
FALLBACK_FONT = "Hiragino Maru Gothic ProN"  # Mac 標準の丸ゴシック（ヒラギノ丸ゴ ProN）
FONT_DIRS = ("/System/Library/Fonts", "/System/Library/AssetsV2", "/Library/Fonts", str(Path.home() / "Library/Fonts"))


def font_installed(name: str) -> bool:
    """字体のファイルが手元にあるか（ファイル名の空白を除いて比べる）."""
    import glob  # noqa: WPS433
    key = name.replace(" ", "").lower()
    for root in FONT_DIRS:
        for f in glob.glob(os.path.join(root, "**", "*.[ot]t[fc]"), recursive=True):
            if key in Path(f).name.replace(" ", "").replace("-", "").lower():
                return True
    return False


def resolve_font(fac: Dict[str, Any]) -> Tuple[str, str]:
    """pptx に書く字体。指定（既定 Zen Maru Gothic）が手元に無ければ Mac 標準の丸ゴシックにする."""
    want = fac.get("font") or "Zen Maru Gothic"
    fb = fac.get("font_fallback") or FALLBACK_FONT
    if want == fb or font_installed(want):
        return want, f"{want}（手元にある）"
    return fb, f"{want} が手元に無いため {fb} にした（施設表の font／font_fallback で変えられる）"


# ---------------------------------------------------------------- pptx
def _emu(v: float) -> int:
    return int(round(v * EMU_PER_PX))


def _rgb(h: str) -> Any:
    from pptx.dml.color import RGBColor  # noqa: WPS433
    return RGBColor.from_string(h.lstrip("#"))


def _set_font(run: Any, name: str, px: float, *, bold: bool = False, color: str = COL["text"]) -> None:
    from pptx.oxml.ns import qn  # noqa: WPS433
    from pptx.util import Pt  # noqa: WPS433
    f = run.font
    f.size = Pt(px * 72 / 150)
    f.bold = bold
    f.color.rgb = _rgb(color)
    f.name = name
    rpr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = rpr.makeelement(qn(tag), {})
            rpr.append(el)
        el.set("typeface", name)


def _text(shape: Any, lines: List[Tuple[str, float, bool, str]], font: str, *, align: str = "center",
          anchor: str = "middle", margin: float = 4, wrap: bool = True) -> None:
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN  # noqa: WPS433
    tf = shape.text_frame
    tf.word_wrap = wrap
    tf.auto_size = None
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, f"margin_{side}", _emu(margin))
    tf.vertical_anchor = {"middle": MSO_ANCHOR.MIDDLE, "top": MSO_ANCHOR.TOP}[anchor]
    for i, (s, px, bold, color) in enumerate(lines):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.alignment = {"center": PP_ALIGN.CENTER, "left": PP_ALIGN.LEFT}[align]
        run = para.add_run()
        run.text = s
        _set_font(run, font, px, bold=bold, color=color)


def _style(shape: Any, fill: Optional[str], line: Optional[str], line_px: float = 0) -> None:
    from pptx.util import Pt  # noqa: WPS433
    if fill:
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(fill)
    else:
        shape.fill.background()
    if line:
        shape.line.color.rgb = _rgb(line)
        shape.line.width = Pt(line_px * 72 / 150)
    else:
        shape.line.fill.background()
    shape.shadow.inherit = False


def marker_geometry(pin: Dict[str, Any], body: Box, mk: Dict[str, Any]) -> Dict[str, Any]:
    """ピンとアイコンをつなぐ形（真上なら短い三角／混んで斜めにずらした時は軸の線）."""
    x, y = pin["x"], pin["y"]
    cx, cy = (body[0] + body[2]) / 2, (body[1] + body[3]) / 2
    straight = abs(cx - x) < 1 and cy < y
    img = fit_box(mk["icon"], body, bottom=(mk["style"] == "above")) if mk.get("icon") else body
    if mk["style"] == "circle":
        r = (body[2] - body[0]) / 2 * 0.92
        d = math.hypot(x - cx, y - cy) or 1
        ex, ey = cx + (x - cx) / d * r, cy + (y - cy) / d * r
    else:
        if straight:
            ex, ey = x, img[3]
        else:
            # 画像の箱の縁で、ピンに向かう所
            d = math.hypot(x - cx, y - cy) or 1
            ux, uy = (x - cx) / d, (y - cy) / d
            hw, hh = (img[2] - img[0]) / 2 * 0.85, (img[3] - img[1]) / 2 * 0.85
            t = min(hw / abs(ux) if ux else 1e9, hh / abs(uy) if uy else 1e9)
            ex, ey = cx + ux * t, cy + uy * t
    return {"img": img, "edge": (ex, ey), "straight": straight, "point": (x, y)}


def _star_pts(x: float, y: float, r: float) -> List[Tuple[float, float]]:
    pts = []
    for i in range(10):
        rr = r if i % 2 == 0 else r * 0.42
        a = -math.pi / 2 + i * math.pi / 5
        pts.append((x + rr * math.cos(a), y + rr * math.sin(a)))
    return pts


def write_pptx(path: Path, base_png: Path, fac: Dict[str, Any], prop: Dict[str, Any], places: List[Dict[str, Any]],
               lay: Dict[str, Any], *, markers: Dict[str, Dict[str, Any]], decor: List[Dict[str, Any]],
               font: str, bubble_style: str = DEFAULT_BUBBLE, parts_dir: Optional[Path] = None) -> None:
    from pptx import Presentation  # noqa: WPS433
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE  # noqa: WPS433
    from pptx.util import Pt  # noqa: WPS433

    prs = Presentation()
    prs.slide_width, prs.slide_height = _emu(PAGE_W), _emu(PAGE_H)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    sh = slide.shapes

    def rect(shapes: Any, kind: Any, b: Box, name: str) -> Any:
        s = shapes.add_shape(kind, _emu(b[0]), _emu(b[1]), _emu(b[2] - b[0]), _emu(b[3] - b[1]))
        s.name = name
        return s

    def pic(shapes: Any, p: Path, b: Box, name: str) -> Any:
        s = shapes.add_picture(str(p), _emu(b[0]), _emu(b[1]), _emu(b[2] - b[0]), _emu(b[3] - b[1]))
        s.name = name
        return s

    bg = sh.add_picture(str(base_png), 0, 0, prs.slide_width, prs.slide_height)
    bg.name = "下地_白地図（OpenStreetMap）"

    tb = lay["fixed"]["title"]
    t = rect(sh, MSO_SHAPE.ROUNDED_RECTANGLE, tb, "タイトル")
    t.adjustments[0] = 0.12
    _style(t, COL["panel"], None)
    _text(t, [(fac.get("title") or prop.get("name") or "", 76, True, COL["text"]),
              (fac.get("title_sub") or "周辺MAP", 76, True, COL["text"])], font)
    fr = rect(sh, MSO_SHAPE.RECTANGLE, (tb[0] + 22, tb[1] + 18, tb[2] - 22, tb[3] - 18), "タイトル_飾り枠")
    _style(fr, None, "#4a4038", 2)
    if lay["copy_lines"]:
        cb = lay["fixed"]["copy"]
        c = sh.add_textbox(_emu(cb[0]), _emu(cb[1]), _emu(cb[2] - cb[0]), _emu(cb[3] - cb[1]))
        c.name = "エリアの一言"
        _text(c, [(s, lay["copy_fs"], True, COL["copy"]) for s in lay["copy_lines"]], font)
    ab = lay["fixed"]["access"]
    if ab:
        a = rect(sh, MSO_SHAPE.ROUNDED_RECTANGLE, ab, "Access")  # PLAQUE は Quick Look で描かれなかった
        _style(a, COL["panel"], COL["line"], 5)
        rows = [("Access", 46, False, COL["text"])]
        rows += [(f"{r['line']}　{r.get('min') or ''}".rstrip(), lay["acc_fs"], True, COL["text"])
                 for r in fac.get("access") or []]
        _text(a, rows, font, margin=14)

    def bubble(b: Box, tip: Tuple[float, float], rows: List[str], fs: float, name: str, seed: int) -> None:
        if bubble_style == "hand" and parts_dir:
            parts_dir.mkdir(parents=True, exist_ok=True)
            png = parts_dir / f"bubble_{seed}.png"
            frame = hand_bubble_png(png, b, tip, seed=seed)
            grp = sh.add_group_shape()
            grp.name = name
            pic(grp.shapes, png, frame, name + "_枠")
            tx = grp.shapes.add_textbox(_emu(b[0]), _emu(b[1]), _emu(b[2] - b[0]), _emu(b[3] - b[1]))
            tx.name = name + "_文字"
            _text(tx, [(ln, fs, True, COL["text"]) for ln in rows], font, margin=0, wrap=False)
            return
        s = rect(sh, MSO_SHAPE.OVAL_CALLOUT, b, name)
        w, h = b[2] - b[0], b[3] - b[1]
        s.adjustments[0] = (tip[0] - (b[0] + w / 2)) / w
        s.adjustments[1] = (tip[1] - (b[1] + h / 2)) / h
        _style(s, "#ffffff", COL["line"], 7)
        _text(s, [(ln, fs, True, COL["text"]) for ln in rows], font, margin=0, wrap=False)

    for i, (d, db) in enumerate(zip(decor, lay["fixed"]["decor"])):
        pic(sh, d["_path"], db, "飾り_" + Path(d["_path"]).stem)
        dbub = lay["fixed"]["decor_bubbles"][i]
        if dbub:
            bubble(dbub["box"], dbub["tip"], dbub["lines"], dbub["fs"], "吹き出し_飾り", 900 + i)

    by_id = {p["id"]: p for p in places}

    def name_of(pid: str) -> str:
        return str(prop.get("name") if pid == "property" else by_id[pid].get("name"))

    # 名前 → 吹き出し → ピン（アイコンと一体。いちばん上）
    for pn in lay["pins"]:
        cl = lay["clusters"][pn["id"]]
        lab = rect(sh, MSO_SHAPE.ROUNDED_RECTANGLE, cl["label"], f"名前_{name_of(pn['id'])}")
        lab.adjustments[0] = 0.5
        _style(lab, "#ffffff", COL["line"], 3)
        color = COL["prop"] if pn["is_property"] else COL["text"]
        rows = [(cl["label_lines"][0], cl["label_fs"], True, color)]
        rows += [(s, cl["label_fs"] * 0.9, True, COL["pin"]) for s in cl["label_lines"][1:]]
        _text(lab, rows, font, margin=2, wrap=False)
    for k, (pid, bub) in enumerate(lay["bubbles"].items()):
        bubble(bub["box"], tail_tip(bub["box"], bub["target"], TAIL_HARD), bub["lines"], bub["fs"], f"吹き出し_{name_of(pid)}", k)
    for pn in lay["pins"]:
        pid = pn["id"]
        mk = markers[pid]
        body = lay["clusters"][pid]["icon"]
        g = marker_geometry(pn, body, mk)
        grp = sh.add_group_shape()
        grp.name = f"ピン_{name_of(pid)}"
        (x, y), (ex, ey) = g["point"], g["edge"]
        if mk["style"] == "circle" and g["straight"]:
            tri = grp.shapes.add_shape(MSO_SHAPE.ISOSCELES_TRIANGLE, _emu(x - 11), _emu(ey - 4), _emu(22),
                                       _emu(max(6, y - ey + 4)))
            tri.rotation = 180
            _style(tri, mk["color"], None)
        else:
            ln = grp.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, _emu(x), _emu(y), _emu(ex), _emu(ey))
            ln.line.color.rgb = _rgb(mk["color"])
            ln.line.width = Pt(3)
        if mk.get("icon"):
            pic(grp.shapes, mk["icon"], g["img"], f"アイコン_{name_of(pid)}")
        if pn["is_property"]:
            st = grp.shapes.add_shape(MSO_SHAPE.STAR_5_POINT, _emu(x - 17), _emu(y - 17), _emu(34), _emu(33))
            _style(st, COL["prop"], "#ffffff", 3)
        elif not (mk["style"] == "circle" and g["straight"]):
            dot = grp.shapes.add_shape(MSO_SHAPE.OVAL, _emu(x - 9), _emu(y - 9), _emu(18), _emu(18))
            _style(dot, mk["color"], "#ffffff", 3)
    prs.save(str(path))


# ---------------------------------------------------------------- ピン確認ページ
PINS_HTML = r"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ピン確認</title>
<style>
body{margin:0;font-family:system-ui,-apple-system,"Hiragino Sans",sans-serif;background:#f6f2ec;color:#222}
header{padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;background:#fff;border-bottom:1px solid #ddd}
header b{font-size:16px} button{font-size:14px;padding:6px 12px;cursor:pointer}
#wrap{position:relative;margin:12px auto;max-width:1400px}
#wrap img{width:100%;display:block;user-select:none;-webkit-user-drag:none}
.pin{position:absolute;transform:translate(-50%,-100%);cursor:grab;touch-action:none;text-align:center}
.pin .dot{width:26px;height:26px;border-radius:50% 50% 50% 0;transform:rotate(-45deg);background:#2f5fd0;border:2px solid #fff;margin:0 auto;box-shadow:0 1px 3px #0006}
.pin.prop .dot{border-radius:2px;background:#c8601f;clip-path:polygon(50% 0,61% 35%,98% 35%,68% 57%,79% 91%,50% 70%,21% 91%,32% 57%,2% 35%,39% 35%);transform:none;width:34px;height:34px;border:none}
.pin .nm{font-size:12px;background:#fff;border:1px solid #333;border-radius:10px;padding:1px 6px;white-space:nowrap;margin-top:4px}
.pin.moved .nm{background:#ffe9a8}
#out{width:100%;height:140px;font-family:ui-monospace,monospace;font-size:12px}
.foot{max-width:1400px;margin:0 auto 24px;padding:0 16px}
</style></head><body>
<header><b>ピン確認</b><span>ピンをドラッグして位置を直す → 「pins.json を保存」。保存したファイルを出力フォルダに置いて組み立てをやり直すと反映されます。</span>
<button id="save">pins.json を保存</button><button id="reset">元に戻す</button></header>
<div id="wrap"><img id="base" src="base.png" alt="白地図"></div>
<div class="foot"><textarea id="out" readonly></textarea>
<p>地図データ © OpenStreetMap contributors（openstreetmap.org/copyright）</p></div>
<script>
const DATA = __DATA__;
const P = DATA.projection;
const img = document.getElementById('base'), wrap = document.getElementById('wrap');
function toPage(lat,lng){const x=lng*Math.PI/180, y=Math.log(Math.tan(Math.PI/4+lat*Math.PI/360));
  return [(x-P.cx)*P.k+P.ox, -(y-P.cy)*P.k+P.oy];}
function toLatLng(px,py){const lng=((px-P.ox)/P.k+P.cx)*180/Math.PI;
  const lat=(2*Math.atan(Math.exp(-(py-P.oy)/P.k+P.cy))-Math.PI/2)*180/Math.PI; return [lat,lng];}
let pts = JSON.parse(JSON.stringify(DATA.points));
function scale(){return img.clientWidth / P.w;}
function draw(){
  wrap.querySelectorAll('.pin').forEach(e=>e.remove());
  pts.forEach(p=>{
    const [x,y]=toPage(p.lat,p.lng), s=scale();
    const el=document.createElement('div'); el.className='pin'+(p.id==='property'?' prop':'')+(p.moved?' moved':'');
    el.style.left=(x*s)+'px'; el.style.top=(y*s)+'px';
    el.innerHTML='<div class="dot"></div><div class="nm"></div>'; el.querySelector('.nm').textContent=p.name;
    el.title=p.name+'  '+p.lat.toFixed(6)+','+p.lng.toFixed(6);
    el.addEventListener('pointerdown',ev=>{
      ev.preventDefault(); el.setPointerCapture(ev.pointerId);
      const r=wrap.getBoundingClientRect();
      // つまんだ所とピンの先（位置）のずれを保つ
      const ox=parseFloat(el.style.left)-(ev.clientX-r.left), oy=parseFloat(el.style.top)-(ev.clientY-r.top);
      const move=e=>{el.style.left=(e.clientX-r.left+ox)+'px'; el.style.top=(e.clientY-r.top+oy)+'px';};
      const up=e=>{el.removeEventListener('pointermove',move); el.removeEventListener('pointerup',up);
        const s=scale(); const [la,lo]=toLatLng((e.clientX-r.left+ox)/s,(e.clientY-r.top+oy)/s);
        p.lat=+la.toFixed(7); p.lng=+lo.toFixed(7); p.moved=true; draw();};
      el.addEventListener('pointermove',move); el.addEventListener('pointerup',up);
    });
    wrap.appendChild(el);
  });
  const o={}; pts.forEach(p=>{o[p.id]={name:p.name,lat:p.lat,lng:p.lng}});
  document.getElementById('out').value=JSON.stringify(o,null,1);
}
document.getElementById('save').onclick=async()=>{
  const text=document.getElementById('out').value;
  try{ if(window.showSaveFilePicker){const h=await showSaveFilePicker({suggestedName:'pins.json'});
      const w=await h.createWritable(); await w.write(text); await w.close(); return;} }catch(e){ if(e.name==='AbortError') return; }
  const a=document.createElement('a'); a.href=URL.createObjectURL(new Blob([text],{type:'application/json'}));
  a.download='pins.json'; a.click();
};
document.getElementById('reset').onclick=()=>{pts=JSON.parse(JSON.stringify(DATA.points)); draw();};
if(img.complete) draw(); else img.onload=draw; window.addEventListener('resize',draw);
</script></body></html>
"""


def write_pins_html(path: Path, proj: FitProjector, prop: Dict[str, Any], places: List[Dict[str, Any]]) -> None:
    pts = [{"id": "property", "name": prop.get("name") or "物件", "lat": prop["lat"], "lng": prop["lng"]}]
    pts += [{"id": p["id"], "name": p.get("name") or p["id"], "lat": p["lat"], "lng": p["lng"]} for p in places]
    data = {"projection": proj.meta(), "points": pts}
    path.write_text(PINS_HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False)), encoding="utf-8")


# ---------------------------------------------------------------- 確認用 PNG
def preview_font() -> Optional[str]:
    """確認用 PNG の字体（手元にある丸ゴシック → 角ゴシック）."""
    import glob  # noqa: WPS433
    env = os.environ.get("SHUHEN_PREVIEW_FONT")
    if env and Path(env).exists():
        return env
    for root in FONT_DIRS:
        for pat in ("*ZenMaruGothic-Bold*", "*ヒラギノ丸ゴ ProN W4*", "*HiraginoMaru*"):
            hits = glob.glob(os.path.join(root, "**", pat), recursive=True)
            if hits:
                return sorted(hits)[0]
    return osm.find_font(True)


def render_preview(out_png: Path, base_png: Path, fac: Dict[str, Any], prop: Dict[str, Any],
                   places: List[Dict[str, Any]], lay: Dict[str, Any], *, markers: Dict[str, Dict[str, Any]],
                   decor: List[Dict[str, Any]], bubble_style: str = DEFAULT_BUBBLE, parts_dir: Optional[Path] = None) -> None:
    """確認用 PNG。pptx と同じ置き場所を Pillow で描く（この Mac の LibreOffice は日本語が四角になるため）."""
    from PIL import Image, ImageDraw, ImageFont  # noqa: WPS433

    S = osm.PNG_SCALE
    img = Image.open(base_png).convert("RGBA").resize((PAGE_W * S, PAGE_H * S))
    dr = ImageDraw.Draw(img)
    fpath = preview_font()

    def F(px: float) -> Any:
        return ImageFont.truetype(fpath, int(px * S)) if fpath else ImageFont.load_default()

    def B(b: Box) -> Tuple[float, float, float, float]:
        return (b[0] * S, b[1] * S, b[2] * S, b[3] * S)

    def lines_in(b: Box, rows: List[Tuple[str, float, str]], gap: float = 1.3) -> None:
        total = sum(px * gap for _, px, _ in rows)
        y = (b[1] + b[3]) / 2 - total / 2
        for s_, px, col in rows:
            dr.text(((b[0] + b[2]) / 2 * S, (y + px * gap / 2) * S), s_, font=F(px), fill=col, anchor="mm")
            y += px * gap

    def paste(path: Path, b: Box) -> None:
        im = Image.open(path).convert("RGBA").resize((max(1, int((b[2] - b[0]) * S)), max(1, int((b[3] - b[1]) * S))))
        img.alpha_composite(im, (int(b[0] * S), int(b[1] * S)))

    def bubble(b: Box, tip: Tuple[float, float], rows: List[str], fs: float, seed: int) -> None:
        if bubble_style == "hand" and parts_dir:
            parts_dir.mkdir(parents=True, exist_ok=True)
            png = parts_dir / f"bubble_{seed}.png"
            frame = hand_bubble_png(png, b, tip, seed=seed)
            paste(png, frame)
        else:
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            a_, b_ = (b[2] - b[0]) / 2, (b[3] - b[1]) / 2
            ang = math.atan2(tip[1] - cy, tip[0] - cx)
            base = [(cx + a_ * 0.92 * math.cos(ang + d), cy + b_ * 0.92 * math.sin(ang + d)) for d in (-0.22, 0.22)]
            tri = [(x * S, y * S) for x, y in (base[0], tip, base[1])]
            dr.polygon(tri, fill="#ffffff", outline=COL["line"], width=7)
            dr.ellipse(B(b), fill="#ffffff", outline=COL["line"], width=int(3.4 * S))
            dr.polygon([tri[0], ((cx + a_ * 0.6 * math.cos(ang)) * S, (cy + b_ * 0.6 * math.sin(ang)) * S), tri[2]],
                       fill="#ffffff")
        lines_in(b, [(r, fs, COL["text"]) for r in rows], 1.4)

    tb = lay["fixed"]["title"]
    dr.rounded_rectangle(B(tb), radius=30 * S, fill=COL["panel"])
    dr.rectangle(B((tb[0] + 22, tb[1] + 18, tb[2] - 22, tb[3] - 18)), outline="#4a4038", width=2 * S)
    lines_in(tb, [(fac.get("title") or prop.get("name") or "", 76, COL["text"]),
                  (fac.get("title_sub") or "周辺MAP", 76, COL["text"])], 1.25)
    if lay["copy_lines"]:
        lines_in(lay["fixed"]["copy"], [(t, lay["copy_fs"], COL["copy"]) for t in lay["copy_lines"]], 1.45)
    ab = lay["fixed"]["access"]
    if ab:
        dr.rounded_rectangle(B(ab), radius=22 * S, fill=COL["panel"], outline=COL["line"], width=int(2.4 * S))
        rows = [("Access", 46, COL["text"])] + [(f"{r['line']}　{r.get('min') or ''}".rstrip(), lay["acc_fs"],
                                                 COL["text"]) for r in fac.get("access") or []]
        lines_in(ab, rows, 1.5)
    for i, (d, db) in enumerate(zip(decor, lay["fixed"]["decor"])):
        paste(d["_path"], db)
        dbub = lay["fixed"]["decor_bubbles"][i]
        if dbub:
            bubble(dbub["box"], dbub["tip"], dbub["lines"], dbub["fs"], 900 + i)
    for pn in lay["pins"]:
        cl = lay["clusters"][pn["id"]]
        dr.rounded_rectangle(B(cl["label"]), radius=(cl["label"][3] - cl["label"][1]) / 2 * S, fill="#ffffff",
                             outline=COL["line"], width=int(1.5 * S))
        rows = [(cl["label_lines"][0], cl["label_fs"], COL["prop"] if pn["is_property"] else COL["text"])]
        rows += [(t, cl["label_fs"] * 0.9, COL["pin"]) for t in cl["label_lines"][1:]]
        lines_in(cl["label"], rows, 1.3)
    for k, (pid, bub) in enumerate(lay["bubbles"].items()):
        bubble(bub["box"], tail_tip(bub["box"], bub["target"], TAIL_HARD), bub["lines"], bub["fs"], k)
    for pn in lay["pins"]:
        mk = markers[pn["id"]]
        g = marker_geometry(pn, lay["clusters"][pn["id"]]["icon"], mk)
        (x, y), (ex, ey) = g["point"], g["edge"]
        if mk["style"] == "circle" and g["straight"]:
            dr.polygon([((x - 11) * S, (ey - 4) * S), (x * S, y * S), ((x + 11) * S, (ey - 4) * S)], fill=mk["color"])
        else:
            dr.line([(x * S, y * S), (ex * S, ey * S)], fill=mk["color"], width=int(3 * 150 / 72 * S))
        if mk.get("icon"):
            paste(mk["icon"], g["img"])
        if pn["is_property"]:
            dr.polygon([(px_ * S, py_ * S) for px_, py_ in _star_pts(x, y, 18)], fill=COL["prop"], outline="#ffffff",
                       width=3)
        elif not (mk["style"] == "circle" and g["straight"]):
            dr.ellipse(((x - 9) * S, (y - 9) * S, (x + 9) * S, (y + 9) * S), fill=mk["color"], outline="#ffffff",
                       width=3 * S)
    img.convert("RGB").save(out_png)


# ---------------------------------------------------------------- まとめ
def resolve_assets_dir(fac: Dict[str, Any], fac_path: Path, given: Optional[Path]) -> Optional[Path]:
    """素材集の場所: --assets → 環境変数 SHUHEN_ASSETS_DIR → 施設表の assets_dir（icons_dir も可）."""
    raw = given or os.environ.get("SHUHEN_ASSETS_DIR") or fac.get("assets_dir") or fac.get("icons_dir")
    if not raw:
        return None
    p = Path(os.path.expanduser(str(raw)))
    if not p.is_absolute():
        p = (fac_path.parent / p).resolve()
    return p if p.is_dir() else None


def build(fac_path: Path, out: Path, *, pins_path: Optional[Path] = None, assets_dir: Optional[Path] = None,
          icon_set: Optional[str] = DEFAULT_ICON_SET, bubble_style: str = DEFAULT_BUBBLE, pbf: Optional[Path] = None,
          preview: bool = True) -> Dict[str, Any]:
    from PIL import Image  # noqa: WPS433

    fac = load_json(fac_path)
    out.mkdir(parents=True, exist_ok=True)
    parts = out / "_parts"
    parts.mkdir(exist_ok=True)
    pins_path = pins_path or (out / "pins.json")
    pins = load_json(pins_path) if pins_path.exists() else {}
    res = resolve_facilities(fac, pins)
    prop, places = res["property"], res["places"]
    assets = resolve_assets_dir(fac, fac_path, assets_dir)
    font, font_note = resolve_font(fac)

    # ピンと一体にするアイコン: 素材集のイラストは「ピンの真上」、同梱の丸アイコンは「アイコン入りの丸ピン」
    markers: Dict[str, Dict[str, Any]] = {}
    icons_used: Dict[str, str] = {}
    for pid, cat in [("property", "property")] + [(p["id"], p["category"]) for p in places]:
        path, kind = find_asset(cat, assets, icon_set)
        style = "above" if kind == "asset" else "circle"
        size = (124 if pid == "property" else 104) if style == "above" else (96 if pid == "property" else 80)
        color = COL["prop"] if pid == "property" else (category_color(cat) if style == "circle" else COL["pin"])
        markers[pid] = {"icon": path, "kind": kind, "style": style, "size": size, "color": color}
        icons_used[pid] = f"{kind}: {path.name if path else 'なし'}"

    decor, sizes = [], []
    for d in fac.get("decor") or []:
        p = None
        if d.get("category"):
            p, _ = find_asset(d["category"], assets, icon_set, allow_builtin=False)
            if p is None and assets:
                p, _ = find_asset(d["category"], assets, None, allow_builtin=False)
        if p is None and d.get("image"):
            p = Path(os.path.expanduser(d["image"]))
            if not p.is_absolute():
                p = (fac_path.parent / p).resolve()
        if p is None or not p.exists():
            res["skipped"].append({"id": "decor", "name": str(d.get("image") or d.get("category")), "reason": "画像が無い"})
            continue
        with Image.open(p) as im:
            w0, h0 = im.size
        dw = float(d.get("width_px") or 380)
        decor.append({**d, "_path": p})
        sizes.append((dw, dw * h0 / w0))
        icons_used["decor_" + p.stem] = f"decor: {p.name}"
    fac_for_layout = {**fac, "decor": [{k: v for k, v in d.items() if k != "_path"} for d in decor]}

    proj = build_base(prop, places, out, pbf=pbf)
    write_pins_html(out / "pins.html", proj, prop, places)
    lay = plan_layout(fac_for_layout, prop, places, proj, sizes, markers)
    write_pptx(out / "map.pptx", out / "base.png", fac, prop, places, lay, markers=markers, decor=decor, font=font,
               bubble_style=bubble_style, parts_dir=parts)
    note = None
    if preview:
        render_preview(out / "preview.png", out / "base.png", fac, prop, places, lay, markers=markers, decor=decor,
                       bubble_style=bubble_style, parts_dir=parts)
    else:
        note = "preview なし（指定）"
    record = {
        "property": {k: prop.get(k) for k in ("name", "lat", "lng", "coord_source", "pos_from")},
        "places": [{k: p.get(k) for k in ("id", "name", "category", "lat", "lng", "min", "coord_source", "pos_from")}
                   for p in places],
        "skipped": res["skipped"],
        "icons": icons_used,
        "icon_set": icon_set or "（指定なし: 素材集の名前順の先頭 → 無ければ同梱）",
        "assets_dir_found": bool(assets),
        "bubble_style": bubble_style,
        "font": font,
        "font_note": font_note,
        "layout": {"pins": lay["pins"], "clusters": {k: {"icon": v["icon"], "label": v["label"]}
                                                     for k, v in lay["clusters"].items()},
                   "bubbles": {k: {"box": v["box"]} for k, v in lay["bubbles"].items()},
                   "fixed": {k: v for k, v in lay["fixed"].items() if k != "decor_bubbles"}},
        "preview_note": note,
        "credit": f"{osm.CREDIT} / https://www.{osm.CREDIT_URL}",
    }
    (out / "layout.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return record


def compare_image(items: List[Tuple[str, Path]], out_png: Path, width: int = 1400) -> None:
    """見比べ用: 確認用 PNG を横に並べ、上に案の名前を書く."""
    from PIL import Image, ImageDraw, ImageFont  # noqa: WPS433
    ims = [Image.open(p).convert("RGB") for _, p in items]
    h = int(width * ims[0].height / ims[0].width)
    head = 70
    W = Image.new("RGB", (width * len(ims) + 20 * (len(ims) + 1), h + head + 20), "#ffffff")
    dr = ImageDraw.Draw(W)
    fp = preview_font()
    f = ImageFont.truetype(fp, 40) if fp else ImageFont.load_default()
    for i, ((label, _), im) in enumerate(zip(items, ims)):
        x = 20 + i * (width + 20)
        dr.text((x, 14), label, font=f, fill="#222222")
        W.paste(im.resize((width, h)), (x, head))
    W.save(out_png)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="周辺MAP v2（OSM 白地図＋施設表 → pptx）")
    ap.add_argument("--facilities", required=True, type=Path, help="施設表 JSON")
    ap.add_argument("--out", required=True, type=Path, help="出力フォルダ")
    ap.add_argument("--pins", type=Path, help="ピン確認ページで保存した pins.json（既定: 出力フォルダの pins.json）")
    ap.add_argument("--assets", type=Path,
                    help="素材集のフォルダ（カテゴリのフォルダに PNG）。既定は環境変数 SHUHEN_ASSETS_DIR か施設表の assets_dir")
    ap.add_argument("--icon-set", default=DEFAULT_ICON_SET,
                    help=f"素材の種類（ファイル名の頭。例 irasutoya／fluent）。builtin なら同梱の丸アイコン（既定 {DEFAULT_ICON_SET}）")
    ap.add_argument("--bubble", choices=("plain", "hand"), default=DEFAULT_BUBBLE,
                    help=f"吹き出し: plain=図形／hand=手描き風の枠（既定 {DEFAULT_BUBBLE}）")
    ap.add_argument("--variants", help="見比べ用に続けて作る。例 'A_いらすとや:irasutoya:hand,B_Fluent:fluent:hand,C_Tabler:builtin:plain'")
    ap.add_argument("--pbf", type=Path, help="OSM の pbf（既定 ~/.cache/shuhen_osm/chubu-latest.osm.pbf）")
    ap.add_argument("--no-preview", action="store_true")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    if a.variants:
        made = []
        for spec in a.variants.split(","):
            label, iset, bstyle = (spec.split(":") + [DEFAULT_ICON_SET, DEFAULT_BUBBLE])[:3]
            sub = a.out / label
            r = build(a.facilities, sub, pins_path=a.pins, assets_dir=a.assets, icon_set=iset or DEFAULT_ICON_SET,
                      bubble_style=bstyle or DEFAULT_BUBBLE, pbf=a.pbf)
            print(f"{label}: 字体 {r['font']} / {r['font_note']}")
            made.append((label.replace("_", " "), sub / "preview.png"))
        compare_image(made, a.out / "compare.png")
        print("出力:", a.out / "compare.png")
        return 0
    r = build(a.facilities, a.out, pins_path=a.pins, assets_dir=a.assets, icon_set=a.icon_set,
              bubble_style=a.bubble, pbf=a.pbf, preview=not a.no_preview)
    for p in r["places"]:
        print(f"- {p['name']}（{p['category']}）{p.get('min') or ''}  位置: {p['pos_from']}")
    for s in r["skipped"]:
        print(f"! 外した: {s['name']}（{s['reason']}）")
    print("字体:", r["font_note"])
    if r["preview_note"]:
        print("preview:", r["preview_note"])
    print("出力:", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

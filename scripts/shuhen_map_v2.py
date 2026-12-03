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

CATEGORIES = ("station", "bus", "supermarket", "convenience", "cafe", "bakery", "park", "mall", "property", "other")
CATEGORY_ALIASES = {
    "駅": "station", "バス": "bus", "バス停": "bus", "スーパー": "supermarket", "コンビニ": "convenience",
    "カフェ": "cafe", "喫茶": "cafe", "パン": "bakery", "ベーカリー": "bakery", "公園": "park",
    "商業施設": "mall", "ショッピングモール": "mall", "モール": "mall", "物件": "property",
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
    o = max(0, m - b[0]) + max(0, m - b[1]) + max(0, b[2] - (PAGE_W - m)) + max(0, b[3] - (PAGE_H - m))
    return o


def centered(cx: float, cy: float, w: float, h: float) -> Box:
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


class Layout:
    def __init__(self) -> None:
        self.obstacles: List[Tuple[Box, float]] = []

    def add(self, b: Box, weight: float = 1.0) -> None:
        self.obstacles.append((b, weight))

    def cost(self, b: Box) -> float:
        c = out_of_page(b) * 5000
        for o, wt in self.obstacles:
            c += overlap(b, o) * wt
        return c

    def best(self, cands: List[Tuple[Box, float]]) -> Box:
        return min(cands, key=lambda bc: self.cost(bc[0]) + bc[1])[0]


def plan_layout(fac: Dict[str, Any], prop: Dict[str, Any], places: List[Dict[str, Any]],
                proj: FitProjector, decor_sizes: List[Tuple[float, float]]) -> Dict[str, Any]:
    """全部の置き場所を決める（ページ座標 150dpi px）。重なりの少ない候補を順に選ぶ."""
    L = Layout()
    L.add(CREDIT_BOX, 3)
    pins = []
    px, py = proj(prop["lat"], prop["lng"])
    pins.append({"id": "property", "x": px, "y": py, "is_property": True})
    for p in places:
        x, y = proj(p["lat"], p["lng"])
        pins.append({"id": p["id"], "x": x, "y": y, "is_property": False})
    for pn in pins:
        L.add((pn["x"] - 22, pn["y"] - 56, pn["x"] + 22, pn["y"] + 4), 6)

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
    L.add(tb, 4)
    L.add(cb, 4)
    decor_boxes = []
    for (dw, dh) in decor_sizes:
        db = (PAGE_W - 20 - dw, PAGE_H - dh, PAGE_W - 20, PAGE_H)
        decor_boxes.append(db)
        L.add(db, 4)
    fixed["decor"] = decor_boxes
    acc_cands = []
    for fy in (0.40, 0.55, 0.25, 0.70):
        y0 = PAGE_H * fy
        acc_cands.append(((24, y0, 24 + acc_w, y0 + acc_h), abs(fy - 0.45) * 1000))
    y0 = PAGE_H - 30 - acc_h
    acc_cands.append(((PAGE_W / 2 - acc_w / 2, y0, PAGE_W / 2 + acc_w / 2, y0 + acc_h), 900))
    fixed["access"] = L.best(acc_cands) if acc else None
    if fixed["access"]:
        L.add(fixed["access"], 4)

    # 施設ごと: アイコン＋名前（ひとかたまり）をピンの近くへ
    icon = 92
    lab_fs = 22
    clusters: Dict[str, Dict[str, Any]] = {}
    items = [{"id": "property", "name": prop.get("name") or "", "min": None, "pin": pins[0]}]
    items += [{"id": p["id"], "name": p.get("name") or "", "min": p.get("min"), "pin": pn}
              for p, pn in zip(places, pins[1:])]
    for it in items:
        pn = it["pin"]
        lines = [it["name"]] + ([it["min"]] if it["min"] else [])
        lw = max(text_w(s, lab_fs) for s in lines) + 44
        lh = lab_fs * 1.35 * len(lines) + 16
        cw, ch = max(icon, lw), icon + 6 + lh
        hx, hy = pn["x"], pn["y"] - 30
        offs = []
        for sc in (1.0, 1.5, 2.1):
            g = 18 * sc
            offs += [(g + cw / 2 + 14, 0), (-(g + cw / 2 + 14), 0), (0, -(g + 26 + ch / 2)), (0, g + 30 + ch / 2),
                     (g + cw / 2, -(g + ch / 2)), (-(g + cw / 2), -(g + ch / 2)),
                     (g + cw / 2, g + ch / 2), (-(g + cw / 2), g + ch / 2)]
        cands = [(centered(hx + dx, hy + dy, cw, ch), math.hypot(dx, dy) * 3) for dx, dy in offs]
        cb = L.best(cands)
        L.add(cb, 8)
        cx = (cb[0] + cb[2]) / 2
        clusters[it["id"]] = {
            "box": cb,
            "icon": (cx - icon / 2, cb[1], cx + icon / 2, cb[1] + icon),
            "label": (cx - lw / 2, cb[1] + icon + 6, cx + lw / 2, cb[3]),
            "label_lines": lines,
            "label_fs": lab_fs,
        }

    # 吹き出し: 一言のある施設だけ。かたまりから少し離れた、何とも重ならない所
    bubbles: Dict[str, Dict[str, Any]] = {}
    b_fs = BUBBLE_FS
    for p in places:
        if not p.get("comment"):
            continue
        lines = wrap_comment(p["comment"])
        bw, bh = bubble_size(lines, b_fs)
        cl = clusters[p["id"]]["box"]
        ccx, ccy = (cl[0] + cl[2]) / 2, (cl[1] + cl[3]) / 2
        cands = []
        for d in (60, 120, 190, 270, 360):
            for a in range(0, 360, 20):
                r = math.radians(a)
                dx = math.cos(r) * ((cl[2] - cl[0]) / 2 + bw / 2 + d)
                dy = math.sin(r) * ((cl[3] - cl[1]) / 2 + bh / 2 + d * 0.7)
                cands.append((centered(ccx + dx, ccy + dy, bw, bh), d * 40))
        bb = L.best(cands)
        L.add(bb, 6)
        bubbles[p["id"]] = {"box": bb, "lines": lines, "fs": b_fs, "target": cl}
    return {"pins": pins, "clusters": clusters, "bubbles": bubbles, "fixed": fixed,
            "copy_lines": copy_lines, "copy_fs": copy_fs, "acc_fs": acc_fs}


def tail_tip(bubble: Box, target: Box, max_len: float = 420) -> Tuple[float, float]:
    """吹き出しのしっぽの先: 吹き出しの中心から target の方へ、target の手前まで（長すぎない）."""
    bx, by = (bubble[0] + bubble[2]) / 2, (bubble[1] + bubble[3]) / 2
    tx, ty = (target[0] + target[2]) / 2, (target[1] + target[3]) / 2
    dx, dy = tx - bx, ty - by
    dist = math.hypot(dx, dy) or 1.0
    ux, uy = dx / dist, dy / dist
    a, b = (bubble[2] - bubble[0]) / 2, (bubble[3] - bubble[1]) / 2
    edge = 1 / math.sqrt((ux / a) ** 2 + (uy / b) ** 2)  # 楕円の縁までの長さ
    # target の箱の縁までの長さ（中心からの直線と箱の交点）
    hw, hh = (target[2] - target[0]) / 2, (target[3] - target[1]) / 2
    t_edge = min(hw / abs(ux) if ux else 1e9, hh / abs(uy) if uy else 1e9)
    reach = dist - t_edge - 6
    length = max(edge + 24, min(reach, edge + max_len))
    return bx + ux * length, by + uy * length


def leader(pin: Dict[str, Any], box: Box) -> Optional[Tuple[float, float, float, float]]:
    """ピンの頭から、アイコン＋名前のかたまりの一番近い所への細い線（離れている時だけ）."""
    hx, hy = pin["x"], pin["y"] - 35
    nx, ny = min(max(hx, box[0]), box[2]), min(max(hy, box[1]), box[3])
    if math.hypot(nx - hx, ny - hy) < 28:
        return None
    return (hx, hy, nx, ny)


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


def icon_path(category: str, icons_dir: Optional[Path]) -> Optional[Path]:
    """松野さんの画像フォルダ（<カテゴリ>.png）を優先。無ければ同梱の代わりアイコン."""
    for d in ([icons_dir] if icons_dir else []) + [ICON_DIR]:
        for ext in (".png", ".PNG", ".jpg", ".jpeg"):
            p = d / f"{category}{ext}"
            if p.exists():
                return p
    p = ICON_DIR / "other.png"
    return p if p.exists() else None


def write_pptx(path: Path, base_png: Path, fac: Dict[str, Any], prop: Dict[str, Any], places: List[Dict[str, Any]],
               lay: Dict[str, Any], *, icons_dir: Optional[Path], decor: List[Dict[str, Any]]) -> None:
    from pptx import Presentation  # noqa: WPS433
    from pptx.enum.shapes import MSO_SHAPE  # noqa: WPS433

    font = fac.get("font") or "Zen Maru Gothic"
    prs = Presentation()
    prs.slide_width, prs.slide_height = _emu(PAGE_W), _emu(PAGE_H)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    sh = slide.shapes

    def rect(kind: Any, b: Box, name: str) -> Any:
        s = sh.add_shape(kind, _emu(b[0]), _emu(b[1]), _emu(b[2] - b[0]), _emu(b[3] - b[1]))
        s.name = name
        return s

    bg = sh.add_picture(str(base_png), 0, 0, prs.slide_width, prs.slide_height)
    bg.name = "下地_白地図（OpenStreetMap）"

    # タイトル・エリアの一言
    tb = lay["fixed"]["title"]
    t = rect(MSO_SHAPE.ROUNDED_RECTANGLE, tb, "タイトル")
    t.adjustments[0] = 0.12
    _style(t, COL["panel"], None)
    _text(t, [(fac.get("title") or prop.get("name") or "", 76, True, COL["text"]),
              (fac.get("title_sub") or "周辺MAP", 76, True, COL["text"])], font)
    inner = (tb[0] + 22, tb[1] + 18, tb[2] - 22, tb[3] - 18)
    fr = rect(MSO_SHAPE.RECTANGLE, inner, "タイトル_飾り枠")
    _style(fr, None, "#4a4038", 2)
    if lay["copy_lines"]:
        c = sh.add_textbox(*[_emu(v) for v in (lay["fixed"]["copy"][0], lay["fixed"]["copy"][1],
                                                lay["fixed"]["copy"][2] - lay["fixed"]["copy"][0],
                                                lay["fixed"]["copy"][3] - lay["fixed"]["copy"][1])])
        c.name = "エリアの一言"
        _text(c, [(s, lay["copy_fs"], True, COL["copy"]) for s in lay["copy_lines"]], font)

    # Access
    ab = lay["fixed"]["access"]
    if ab:
        a = rect(MSO_SHAPE.PLAQUE, ab, "Access")
        _style(a, COL["panel"], COL["line"], 5)
        rows = [("Access", 46, False, COL["text"])]
        rows += [(f"{r['line']}　{r.get('min') or ''}".rstrip(), lay["acc_fs"], True, COL["text"])
                 for r in fac.get("access") or []]
        _text(a, rows, font, margin=14)

    # 飾り（家族のイラストなど、松野さんの素材）と、その吹き出し
    for d, db in zip(decor, lay["fixed"]["decor"]):
        pic = sh.add_picture(str(d["_path"]), _emu(db[0]), _emu(db[1]), _emu(db[2] - db[0]), _emu(db[3] - db[1]))
        pic.name = "飾り_" + Path(d["_path"]).stem
        if d.get("comment"):
            lines = wrap_comment(d["comment"], 9)
            fs = BUBBLE_FS
            bw, bh = bubble_size(lines, fs)
            bx1 = db[2] - 10
            bb = (bx1 - bw, db[1] - bh - 30, bx1, db[1] - 30)
            _bubble(sh, bb, (db[0] + (db[2] - db[0]) * 0.55, db[1] + 20), lines, fs, font, "吹き出し_飾り")

    # 施設: つなぎ線 → アイコン → 名前 → ピン → 吹き出し
    from pptx.enum.shapes import MSO_CONNECTOR  # noqa: WPS433
    from pptx.util import Pt  # noqa: WPS433
    by_id = {p["id"]: p for p in places}
    for pn in lay["pins"]:
        ln = leader(pn, lay["clusters"][pn["id"]]["box"])
        if ln:
            c = sh.add_connector(MSO_CONNECTOR.STRAIGHT, *[_emu(v) for v in ln])
            c.name = "つなぎ線_" + str(prop.get("name") if pn["is_property"] else by_id[pn["id"]].get("name"))
            c.line.color.rgb = _rgb("#555555")
            c.line.width = Pt(1.5)
            c.line.dash_style = 4  # MSO_LINE.DASH
    for pn in lay["pins"]:
        pid = pn["id"]
        cl = lay["clusters"][pid]
        cat = "property" if pn["is_property"] else by_id[pid]["category"]
        nm = prop.get("name") if pn["is_property"] else by_id[pid].get("name")
        ip = icon_path(cat, icons_dir)
        if ip:
            b = cl["icon"]
            pic = sh.add_picture(str(ip), _emu(b[0]), _emu(b[1]), _emu(b[2] - b[0]), _emu(b[3] - b[1]))
            pic.name = f"アイコン_{nm}"
        lb = cl["label"]
        lab = rect(MSO_SHAPE.ROUNDED_RECTANGLE, lb, f"名前_{nm}")
        lab.adjustments[0] = 0.5
        _style(lab, "#ffffff", COL["line"], 3)
        color = COL["prop"] if pn["is_property"] else COL["text"]
        rows = [(cl["label_lines"][0], cl["label_fs"], True, color)]
        rows += [(s, cl["label_fs"] * 0.9, True, COL["pin"]) for s in cl["label_lines"][1:]]
        _text(lab, rows, font, margin=2, wrap=False)
    for pid, bub in lay["bubbles"].items():
        nm = by_id[pid].get("name")
        tip = tail_tip(bub["box"], bub["target"])
        _bubble(sh, bub["box"], tip, bub["lines"], bub["fs"], font, f"吹き出し_{nm}")
    for pn in lay["pins"]:  # ピンはいちばん上（吹き出しのしっぽに隠れないように）
        nm = prop.get("name") if pn["is_property"] else by_id[pn["id"]].get("name")
        _pin(sh, pn["x"], pn["y"], pn["is_property"], nm)
    prs.save(str(path))


def _pin(sh: Any, x: float, y: float, is_property: bool, name: str) -> None:
    from pptx.enum.shapes import MSO_SHAPE  # noqa: WPS433
    if is_property:
        s = sh.add_shape(MSO_SHAPE.STAR_5_POINT, _emu(x - 26), _emu(y - 52), _emu(52), _emu(50))
        s.name = f"ピン_{name}"
        _style(s, COL["prop"], "#ffffff", 3)
        return
    grp = sh.add_group_shape()
    grp.name = f"ピン_{name}"
    tri = grp.shapes.add_shape(MSO_SHAPE.ISOSCELES_TRIANGLE, _emu(x - 10), _emu(y - 26), _emu(20), _emu(26))
    tri.rotation = 180
    _style(tri, COL["pin"], None)
    head = grp.shapes.add_shape(MSO_SHAPE.OVAL, _emu(x - 17), _emu(y - 52), _emu(34), _emu(34))
    _style(head, COL["pin"], "#ffffff", 3)


def _bubble(sh: Any, b: Box, tip: Tuple[float, float], lines: List[str], fs: float, font: str, name: str) -> None:
    from pptx.enum.shapes import MSO_SHAPE  # noqa: WPS433
    s = sh.add_shape(MSO_SHAPE.OVAL_CALLOUT, _emu(b[0]), _emu(b[1]), _emu(b[2] - b[0]), _emu(b[3] - b[1]))
    s.name = name
    w, h = b[2] - b[0], b[3] - b[1]
    s.adjustments[0] = (tip[0] - (b[0] + w / 2)) / w
    s.adjustments[1] = (tip[1] - (b[1] + h / 2)) / h
    _style(s, "#ffffff", COL["line"], 5)
    _text(s, [(ln, fs, True, COL["text"]) for ln in lines], font, margin=0, wrap=False)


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
    for root in ("/System/Library/AssetsV2", "/System/Library/Fonts", "/Library/Fonts", str(Path.home() / "Library/Fonts")):
        for pat in ("*ZenMaruGothic-Bold*", "*ヒラギノ丸ゴ ProN W4*", "*HiraginoMaru*"):
            hits = glob.glob(os.path.join(root, "**", pat), recursive=True)
            if hits:
                return sorted(hits)[0]
    return osm.find_font(True)


def render_preview(out_png: Path, base_png: Path, fac: Dict[str, Any], prop: Dict[str, Any],
                   places: List[Dict[str, Any]], lay: Dict[str, Any], *, icons_dir: Optional[Path],
                   decor: List[Dict[str, Any]]) -> None:
    """確認用 PNG。pptx と同じ置き場所を Pillow で描く（LibreOffice は日本語が四角になるため使わない）。

    字体は手元のもの（Canva では pptx の字体で出る）。配布には pptx（または Canva で直したもの）を使う.
    """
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
        im = Image.open(path).convert("RGBA").resize((int((b[2] - b[0]) * S), int((b[3] - b[1]) * S)))
        img.alpha_composite(im, (int(b[0] * S), int(b[1] * S)))

    def bubble(b: Box, tip: Tuple[float, float], rows: List[str], fs: float) -> None:
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        a_, b_ = (b[2] - b[0]) / 2, (b[3] - b[1]) / 2
        ang = math.atan2(tip[1] - cy, tip[0] - cx)
        base = [(cx + a_ * 0.92 * math.cos(ang + d), cy + b_ * 0.92 * math.sin(ang + d)) for d in (-0.22, 0.22)]
        tri = [(x * S, y * S) for x, y in (base[0], tip, base[1])]
        dr.polygon(tri, fill="#ffffff", outline=COL["line"], width=5)
        dr.ellipse(B(b), fill="#ffffff", outline=COL["line"], width=int(2.4 * S))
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
    for d, db in zip(decor, lay["fixed"]["decor"]):
        paste(d["_path"], db)
        if d.get("comment"):
            rows = wrap_comment(d["comment"], 9)
            fs = BUBBLE_FS
            bw, bh = bubble_size(rows, fs)
            bb = (db[2] - 10 - bw, db[1] - bh - 30, db[2] - 10, db[1] - 30)
            bubble(bb, (db[0] + (db[2] - db[0]) * 0.55, db[1] + 20), rows, fs)
    by_id = {p["id"]: p for p in places}
    for pn in lay["pins"]:
        ln = leader(pn, lay["clusters"][pn["id"]]["box"])
        if ln:
            x0, y0, x1, y1 = ln
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 10))
            for i in range(0, n, 2):
                dr.line([((x0 + (x1 - x0) * i / n) * S, (y0 + (y1 - y0) * i / n) * S),
                         ((x0 + (x1 - x0) * (i + 1) / n) * S, (y0 + (y1 - y0) * (i + 1) / n) * S)],
                        fill="#555555", width=3)
    for pn in lay["pins"]:
        cl = lay["clusters"][pn["id"]]
        cat = "property" if pn["is_property"] else by_id[pn["id"]]["category"]
        ip = icon_path(cat, icons_dir)
        if ip:
            paste(ip, cl["icon"])
        dr.rounded_rectangle(B(cl["label"]), radius=(cl["label"][3] - cl["label"][1]) / 2 * S, fill="#ffffff",
                             outline=COL["line"], width=int(1.5 * S))
        rows = [(cl["label_lines"][0], cl["label_fs"], COL["prop"] if pn["is_property"] else COL["text"])]
        rows += [(t, cl["label_fs"] * 0.9, COL["pin"]) for t in cl["label_lines"][1:]]
        lines_in(cl["label"], rows, 1.3)
    for pid, bub in lay["bubbles"].items():
        bubble(bub["box"], tail_tip(bub["box"], bub["target"]), bub["lines"], bub["fs"])
    for pn in lay["pins"]:  # ピンはいちばん上
        x, y = pn["x"], pn["y"]
        if pn["is_property"]:
            pts = []
            for i in range(10):
                r = 27 if i % 2 == 0 else 11
                a = -math.pi / 2 + i * math.pi / 5
                pts.append(((x + r * math.cos(a)) * S, (y - 26 + r * math.sin(a)) * S))
            dr.polygon(pts, fill=COL["prop"], outline="#ffffff", width=3)
        else:
            dr.polygon([((x - 10) * S, (y - 30) * S), (x * S, y * S), ((x + 10) * S, (y - 30) * S)], fill=COL["pin"])
            dr.ellipse(((x - 17) * S, (y - 52) * S, (x + 17) * S, (y - 18) * S), fill=COL["pin"], outline="#ffffff",
                       width=3 * S)
    img.convert("RGB").save(out_png)


# ---------------------------------------------------------------- まとめ
def build(fac_path: Path, out: Path, *, pins_path: Optional[Path] = None, icons_dir: Optional[Path] = None,
          pbf: Optional[Path] = None, preview: bool = True) -> Dict[str, Any]:
    from PIL import Image  # noqa: WPS433

    fac = load_json(fac_path)
    out.mkdir(parents=True, exist_ok=True)
    pins_path = pins_path or (out / "pins.json")
    pins = load_json(pins_path) if pins_path.exists() else {}
    res = resolve_facilities(fac, pins)
    prop, places = res["property"], res["places"]
    icons_dir = icons_dir or (Path(os.path.expanduser(fac["icons_dir"])) if fac.get("icons_dir") else None)
    if icons_dir and not icons_dir.is_absolute():
        icons_dir = (fac_path.parent / icons_dir).resolve()

    decor = []
    sizes = []
    for d in fac.get("decor") or []:
        p = Path(os.path.expanduser(d["image"]))
        if not p.is_absolute():
            p = (fac_path.parent / p).resolve()
        if not p.exists():
            res["skipped"].append({"id": "decor", "name": str(p.name), "reason": "画像が無い"})
            continue
        w0, h0 = Image.open(p).size
        dw = float(d.get("width_px") or 380)
        decor.append({**d, "_path": p})
        sizes.append((dw, dw * h0 / w0))

    proj = build_base(prop, places, out, pbf=pbf)
    write_pins_html(out / "pins.html", proj, prop, places)
    lay = plan_layout(fac, prop, places, proj, sizes)
    write_pptx(out / "map.pptx", out / "base.png", fac, prop, places, lay, icons_dir=icons_dir, decor=decor)
    note = None
    if preview:
        render_preview(out / "preview.png", out / "base.png", fac, prop, places, lay, icons_dir=icons_dir, decor=decor)
    else:
        note = "preview なし（指定）"
    icon_used = {p["category"]: str(icon_path(p["category"], icons_dir)) for p in places}
    icon_used["property"] = str(icon_path("property", icons_dir))
    record = {
        "property": {k: prop.get(k) for k in ("name", "lat", "lng", "coord_source", "pos_from")},
        "places": [{k: p.get(k) for k in ("id", "name", "category", "lat", "lng", "min", "coord_source", "pos_from")}
                   for p in places],
        "skipped": res["skipped"],
        "icons": icon_used,
        "layout": {"pins": lay["pins"], "clusters": {k: {"box": v["box"]} for k, v in lay["clusters"].items()},
                   "bubbles": {k: {"box": v["box"]} for k, v in lay["bubbles"].items()}, "fixed": lay["fixed"]},
        "preview_note": note,
        "credit": f"{osm.CREDIT} / https://www.{osm.CREDIT_URL}",
    }
    (out / "layout.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return record


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="周辺MAP v2（OSM 白地図＋施設表 → pptx）")
    ap.add_argument("--facilities", required=True, type=Path, help="施設表 JSON")
    ap.add_argument("--out", required=True, type=Path, help="出力フォルダ")
    ap.add_argument("--pins", type=Path, help="ピン確認ページで保存した pins.json（既定: 出力フォルダの pins.json）")
    ap.add_argument("--icons", type=Path, help="カテゴリ名.png を入れた画像フォルダ（無ければ同梱アイコン）")
    ap.add_argument("--pbf", type=Path, help="OSM の pbf（既定 ~/.cache/shuhen_osm/chubu-latest.osm.pbf）")
    ap.add_argument("--no-preview", action="store_true")
    a = ap.parse_args(argv)
    r = build(a.facilities, a.out, pins_path=a.pins, icons_dir=a.icons, pbf=a.pbf, preview=not a.no_preview)
    for p in r["places"]:
        print(f"- {p['name']}（{p['category']}）{p.get('min') or ''}  位置: {p['pos_from']}")
    for s in r["skipped"]:
        print(f"! 外した: {s['name']}（{s['reason']}）")
    if r["preview_note"]:
        print("preview:", r["preview_note"])
    print("出力:", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

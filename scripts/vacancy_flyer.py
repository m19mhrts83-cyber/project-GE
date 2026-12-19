#!/usr/bin/env python3
"""空室の募集図面（pptx）と周辺MAPの下書きを、物件の事実1枚（facts.json）から作る。

物件に依らない作り。物件名・金額・写真・図面の型は全部リポの外（OneDrive の物件フォルダ）に置き、
このスクリプトには書かない。AI は呼ばない（文字・数字・写真はすべて facts.json と型から）。

流れ（工程番号は 515 のフロー `空室募集図面_フロー_20261219.md` と同じ）
  2 facts 下書き  : `template` で空の facts を出す／`extract` で前回図面の左欄から下書きを起こす
                    （分からない所は "要確認"。AI が購入時書類から埋めるのはこのあと）
  3 facts 確認    : 松野さん（このスクリプトは `check` で「要確認」の一覧を出すだけ）
  4 生成          : `build` 図面 pptx ／ `map` 周辺MAP（OSM の白地図・shuhen_map_v2）
  5 点検          : `preview` LibreOffice で描いて PNG。崩れたら facts か型の設定を直して 4 へ
  6 以降          : PDF は松野さんが PowerPoint で出す。配置・送信はしない

使い方
  python scripts/vacancy_flyer.py template > facts.json
  python scripts/vacancy_flyer.py extract --pptx 前回図面.pptx --layout 型.json > facts_draft.json
  python scripts/vacancy_flyer.py check   --facts facts.json
  python scripts/vacancy_flyer.py build   --facts facts.json --out 出力.pptx
  python scripts/vacancy_flyer.py preview --pptx 出力.pptx --layout 型.json --out 確認用.png
  python scripts/vacancy_flyer.py map     --facts facts.json --out 出力フォルダ
  python scripts/vacancy_flyer.py all     --facts facts.json --out 出力フォルダ   # build+preview+map

守ること
- 既存ファイルは上書きしない（出力先が既にあれば止まる。--force でも型・facts は書き換えない）
- 地図は OSM の白地図だけ（Google マップの画面は使わない）。徒歩分数は facts の値をそのまま出す
  （測り直しは scripts/shuhen_osm_map.py の measured.md＝道のり 80m=1分）
- 画像は AI に描かせない。写真が無い枠は灰色の「写真（要差し替え）」を置く

型（前回図面の pptx）と型の設定（layout json）の書き方は docs の 515 フォルダ
`空室募集図面_フロー_20261219.md` を参照。
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

UNKNOWN = "要確認"
KEEP = "@keep"
EMU_PER_PT = 12700
SOFFICE = os.environ.get("SOFFICE", "/Applications/LibreOffice.app/Contents/MacOS/soffice")

FACTS_TEMPLATE: Dict[str, Any] = {
    "schema": "vacancy_facts/1",
    "_note": "募集の事実1枚。分からない所は null か「要確認」のまま（AI で埋めない）。パスはこのファイルからの相対でよい",
    "property": {"name": None, "room": None, "address": None, "lat": None, "lng": None, "coord_source": None},
    "building": {"layout": None, "area": None, "structure": None, "built": None, "status": None},
    "access": [{"line": None, "station": None, "min": None}],
    "equipment": [],
    "lifeline": None,
    "nearby": [],
    "conditions": [{"label": "家賃", "value": None}, {"label": "管理費", "value": None},
                   {"label": "敷金", "value": None}, {"label": "礼金", "value": None}],
    "bike": None,
    "parking": None,
    "flyer": {
        "type_pptx": None, "type_layout": None,
        "catch": None, "headline": None, "subcatch": None,
        "campaign": None, "discount": None, "bubble": None,
        "exterior": None, "floorplan": None, "keep_arrows": False,
        "photos": {}, "cards": [],
    },
    "map": {"title_sub": "周辺MAP", "area_copy": None, "assets_dir": None, "font": "Zen Maru Gothic",
            "places": [], "decor": []},
    "sources": {},
}


# ---------------------------------------------------------------- facts

def load_json(p: Path) -> Dict[str, Any]:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def is_unknown(v: Any) -> bool:
    return v is None or (isinstance(v, str) and (not v.strip() or UNKNOWN in v))


def show(v: Any) -> str:
    return UNKNOWN if is_unknown(v) else str(v)


def resolve_path(base: Path, p: Optional[str]) -> Optional[Path]:
    if not p or p == KEEP:
        return None
    q = Path(os.path.expanduser(p))
    return q if q.is_absolute() else (base / q).resolve()


def unknown_fields(facts: Dict[str, Any]) -> List[str]:
    """「要確認」の場所を一覧にする（松野さんの確認用。工程3）。"""
    out: List[str] = []

    def walk(v: Any, path: str) -> None:
        if path.startswith(("sources", "_", "schema", "map.assets_dir", "map.decor")):
            return
        if isinstance(v, dict):
            for k, x in v.items():
                if not str(k).startswith("_"):
                    walk(x, f"{path}.{k}" if path else str(k))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{path}[{i}]")
        elif isinstance(v, str) and UNKNOWN in v:
            out.append(path)
        elif v is None and re.sub(r"\[\d+\]", "", path.split(".")[0]) in ("property", "building", "access", "conditions", "lifeline",
                                                  "bike", "parking"):
            out.append(path)

    walk(facts, "")
    return out


# ---------------------------------------------------------------- 左欄（2列の文字枠）

def text_units(s: str) -> float:
    """全角=1、半角=0.5 の幅。"""
    return sum(0.5 if unicodedata.east_asian_width(c) in ("Na", "H") else 1.0 for c in s)


def wrap_items(items: Sequence[str], limit: float, sep: str = "、") -> List[str]:
    """項目を区切りで続け、1行が limit を超えない所で折る（項目の途中では折らない）。"""
    lines: List[str] = []
    cur = ""
    for i, it in enumerate(items):
        piece = it + (sep if i < len(items) - 1 else "")
        if cur and text_units(cur + piece) > limit:
            lines.append(cur)
            cur = piece
        else:
            cur += piece
    if cur:
        lines.append(cur)
    return lines


def left_rows(facts: Dict[str, Any], value_limit: float = 19.5) -> List[Tuple[str, List[Any]]]:
    """左欄の行（見出し, 内容）。内容は文字列か (小見出し, 値) の組。"""
    p, b = facts.get("property") or {}, facts.get("building") or {}
    rows: List[Tuple[str, List[Any]]] = []
    rows.append(("所在地", [show(p.get("address"))]))
    acc = []
    for a in facts.get("access") or []:
        line, sta, mn = a.get("line"), a.get("station"), a.get("min")
        acc.append(f"{show(line)}／{show(sta)} {show(mn)}")
    rows.append(("交通", acc or [UNKNOWN]))
    built = b.get("built")
    built_s = show(built) + ("築" if not is_unknown(built) and not str(built).endswith("築") else "")
    rows.append(("建物", [("間取り", show(b.get("layout"))), ("専有面積", show(b.get("area"))),
                          ("構造", show(b.get("structure"))), ("築年", built_s), ("現状", show(b.get("status")))]))
    eq = [e for e in facts.get("equipment") or [] if e]
    rows.append(("設備", wrap_items(eq, value_limit) if eq else [UNKNOWN]))
    rows.append(("ライフライン", [show(facts.get("lifeline"))]))
    near = [n["name"] if isinstance(n, dict) else n for n in facts.get("nearby") or []]
    near = [n for n in near if n]
    if near:
        rows.append(("近隣施設", near))
    conds = [(c.get("label") or "", show(c.get("value"))) for c in facts.get("conditions") or []]
    rows.append(("募集条件", conds or [UNKNOWN]))
    rows.append(("駐輪場", [show(facts.get("bike"))]))
    rows.append(("駐車場", [show(facts.get("parking"))]))
    return rows


def _textbox(slide: Any, x: float, y: float, w: float, h: float, text: str, font: str, size: float,
             name: str) -> Any:
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Pt

    box = slide.shapes.add_textbox(Pt(x), Pt(y), Pt(w), Pt(h))
    box.name = name
    tf = box.text_frame
    tf.word_wrap = False
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.TOP
    para = tf.paragraphs[0]
    para.alignment = PP_ALIGN.LEFT
    r = para.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.color.rgb = RGBColor(0, 0, 0)
    _set_typeface(r, font)
    return box


def draw_left(slide: Any, slide_h_emu: int, rows: List[Tuple[str, List[Any]]], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """左欄を見出し列と内容列の2列の文字枠で描く（空白で位置合わせしない）。入りきらない時は行の高さを詰める。"""
    font = cfg.get("font", "Hiragino Maru Gothic ProN")
    size, lsize = float(cfg.get("size", 31)), float(cfg.get("label_size", 29))
    pitch, gap = float(cfg.get("pitch", 45)), float(cfg.get("gap", 14))
    top, bottom = float(cfg.get("top", 676)), float(cfg.get("bottom", slide_h_emu / EMU_PER_PT - 20))
    xl, wl = cfg.get("label_x", 56), cfg.get("label_w", 180)
    xv, wv = cfg.get("value_x", 240), cfg.get("value_w", 535)
    xs, ws = cfg.get("sub_x", 240), cfg.get("sub_w", 170)
    xsv, wsv = cfg.get("subv_x", 410), cfg.get("subv_w", 365)
    n_lines = sum(len(items) for _, items in rows)
    need = n_lines * pitch + len(rows) * gap
    scale = min(1.0, (bottom - top) / need) if need else 1.0
    pitch, gap, size, lsize = pitch * scale, gap * scale, size * scale, lsize * scale
    y = top
    k = 0
    for label, items in rows:
        _textbox(slide, xl, y, wl, pitch, label, font, lsize, f"左欄_見出し_{label}")
        for it in items:
            k += 1
            if isinstance(it, tuple):
                _textbox(slide, xs, y, ws, pitch, it[0], font, size, f"左欄_小見出し_{label}_{k}")
                _textbox(slide, xsv, y, wsv, pitch, it[1], font, size, f"左欄_値_{label}_{k}")
            else:
                _textbox(slide, xv, y, wv, pitch, it, font, size, f"左欄_値_{label}_{k}")
            y += pitch
        y += gap
    return {"bottom_pt": round(y, 1), "scale": round(scale, 3), "lines": n_lines}


# ---------------------------------------------------------------- pptx の部品

def shape_by_id(slide: Any, sid: int) -> Any:
    for s in slide.shapes:
        if s.shape_id == int(sid):
            return s
    raise KeyError(f"型に図形 {sid} が無い（型の設定 json を見直す）")


def find_shape(slide: Any, sid: int) -> Optional[Any]:
    try:
        return shape_by_id(slide, sid)
    except KeyError:
        return None


def remove_shape(shape: Any) -> None:
    el = shape._element
    el.getparent().remove(el)


def set_lines(shape: Any, lines: Sequence[str]) -> None:
    """段落ごとに、先頭ランの書式を残して文字だけ差し替える。段落の数は lines に合わせる。"""
    from pptx.oxml.ns import qn

    tf = shape.text_frame
    paras = list(tf.paragraphs)
    while len(paras) < len(lines):
        new = copy.deepcopy(paras[-1]._p)
        paras[-1]._p.addnext(new)
        paras = list(tf.paragraphs)
    for i, para in enumerate(paras):
        if i >= len(lines):
            para._p.getparent().remove(para._p)
            continue
        runs = para.runs
        if not runs:
            para.add_run()
            runs = para.runs
        for r in runs[1:]:
            r._r.getparent().remove(r._r)
        for el in para._p.findall(qn("a:br")):
            para._p.remove(el)
        # 段落の中の改行（\v）は <a:br/> にする（PowerPoint の Shift+Enter と同じ）
        parts = lines[i].split("\x0b")
        runs[0].text = parts[0]
        prev = runs[0]._r
        for part in parts[1:]:
            br = prev.makeelement(qn("a:br"), {})
            rpr = prev.find(qn("a:rPr"))
            if rpr is not None:
                br.append(copy.deepcopy(rpr))
            prev.addnext(br)
            nr = copy.deepcopy(runs[0]._r)
            nr.find(qn("a:t")).text = part
            br.addnext(nr)
            prev = nr


def as_lines(v: Any) -> List[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return v.split("\n")
    return [str(x) for x in v]


def cover_crop(img_path: Path, box_w: float, box_h: float, focus: Sequence[float] = (0.5, 0.5)) -> Tuple[float, ...]:
    from PIL import Image

    with Image.open(img_path) as im:
        w, h = im.size
    target, src = box_w / box_h, w / h
    l = t = r = b = 0.0
    if src > target:
        keep = target / src
        l = min(max(focus[0] - keep / 2, 0), 1 - keep)
        r = 1 - keep - l
    else:
        keep = src / target
        t = min(max(focus[1] - keep / 2, 0), 1 - keep)
        b = 1 - keep - t
    return l, t, r, b


PLACEHOLDER_FONT = "Hiragino Sans"


def _set_typeface(run: Any, font: str) -> None:
    from pptx.oxml.ns import qn

    run.font.name = font
    rpr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = rpr.makeelement(qn(tag), {})
            rpr.append(el)
        el.set("typeface", font)


def _insert_like(old: Any, new_el: Any) -> None:
    old._element.addprevious(new_el)


def replace_picture(slide: Any, old: Any, img: Optional[Path], *, fit: str = "cover",
                    focus: Sequence[float] = (0.5, 0.5), placeholder: str = "写真（要差し替え）",
                    name: Optional[str] = None) -> str:
    """型の写真を同じ位置・大きさ・傾きで差し替える。img が無ければ灰色の札。戻り値は何をしたか。"""
    from PIL import Image
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Pt

    x, y, w, h, rot = old.left, old.top, old.width, old.height, old.rotation
    nm = name or old.name
    if img is not None and img.exists():
        if fit == "contain":  # 間取り図は切らない
            with Image.open(img) as im:
                iw, ih = im.size
            s = min(w / iw, h / ih)
            nw, nh = int(iw * s), int(ih * s)
            pic = slide.shapes.add_picture(str(img), x + (w - nw) // 2, y + (h - nh) // 2, nw, nh)
        else:
            pic = slide.shapes.add_picture(str(img), x, y, w, h)
            pic.crop_left, pic.crop_top, pic.crop_right, pic.crop_bottom = cover_crop(img, w, h, focus)
        pic.rotation = rot
        pic.name = nm
        _insert_like(old, pic._element)
        remove_shape(old)
        return "差し替え"
    box = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, w, h)
    box.rotation = rot
    box.name = f"{nm}_要差し替え"
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor(0xD9, 0xD9, 0xD9)
    box.line.color.rgb = RGBColor(0x80, 0x80, 0x80)
    tf = box.text_frame
    tf.text = placeholder
    p0 = tf.paragraphs[0]
    p0.alignment = PP_ALIGN.CENTER
    p0.runs[0].font.size = Pt(max(14, min(40, h / EMU_PER_PT / 6)))
    p0.runs[0].font.color.rgb = RGBColor(0x40, 0x40, 0x40)
    _set_typeface(p0.runs[0], PLACEHOLDER_FONT)
    _insert_like(old, box._element)
    remove_shape(old)
    return "要差し替え（写真なし）"


# ---------------------------------------------------------------- build

def _check_new_file(p: Path, force: bool = False) -> None:
    if p.exists() and not force:
        raise SystemExit(f"出力先が既にある（上書きしない）: {p}")


def build_flyer(facts_path: Path, out: Path, *, type_pptx: Optional[Path] = None,
                type_layout: Optional[Path] = None, force: bool = False) -> Dict[str, Any]:
    from pptx import Presentation

    facts = load_json(facts_path)
    base = facts_path.parent
    fl = facts.get("flyer") or {}
    tp = type_pptx or resolve_path(base, fl.get("type_pptx"))
    tl = type_layout or resolve_path(base, fl.get("type_layout"))
    if not tp or not tp.exists():
        raise SystemExit("型の pptx が無い（facts.flyer.type_pptx か --type-pptx）")
    if not tl or not tl.exists():
        raise SystemExit("型の設定 json が無い（facts.flyer.type_layout か --type-layout）")
    out = Path(out)
    if out.resolve() == tp.resolve():
        raise SystemExit("型と出力が同じファイル（型は読むだけ）")
    _check_new_file(out, force)
    lay = load_json(tl)
    lay_base = tl.parent
    prs = Presentation(str(tp))
    slide = prs.slides[int(lay.get("slide", 0))]
    log: Dict[str, Any] = {"type_pptx": tp.name, "type_layout": tl.name, "actions": [], "unknown": []}

    def act(what: str, how: str) -> None:
        log["actions"].append(f"{what}: {how}")

    # 1) 文字（物件名・見出し・吹き出し）
    p = facts.get("property") or {}
    texts = lay.get("text") or {}
    values: Dict[str, List[str]] = {
        "name": as_lines(p.get("name")),
        "catch": as_lines(fl.get("catch")),
        "headline": as_lines(fl.get("headline")),
        "subcatch": as_lines(fl.get("subcatch")),
        "campaign": as_lines(fl.get("campaign")),
        "bubble": as_lines(fl.get("bubble")),
    }
    disc = fl.get("discount") or {}
    values["discount_lead"] = as_lines(disc.get("lead"))
    dl = as_lines(disc.get("lines"))
    for i, sid in enumerate(texts.get("discount_lines") or []):
        values[f"discount_{i}"] = [dl[i]] if i < len(dl) else []
    removed_groups = lay.get("remove_with") or {}
    for role, sid in list(texts.items()) + [(f"discount_{i}", s) for i, s in
                                            enumerate(texts.get("discount_lines") or [])]:
        if role == "discount_lines":
            continue
        shape = find_shape(slide, sid)
        if shape is None:
            act(role, f"型に図形 {sid} が無い")
            continue
        v = values.get(role) or []
        if v and not all(is_unknown(x) for x in v):
            set_lines(shape, v)
            act(role, "facts から")
        elif role == "name":
            set_lines(shape, [UNKNOWN])
            act(role, UNKNOWN)
        else:
            remove_shape(shape)
            act(role, "facts に無いので外した")
            group_key = "discount" if role.startswith("discount") else role
            for extra in removed_groups.get(group_key, []):
                e = find_shape(slide, extra)
                if e is not None:
                    remove_shape(e)
            removed_groups.pop(group_key, None)

    # 2) 外観・間取り・矢印
    for role, fit in (("exterior", "cover"), ("floorplan", "contain")):
        sid = lay.get(role)
        if sid is None:
            continue
        val = fl.get(role)
        if val == KEEP:
            act(role, "型のまま（@keep）")
            continue
        shape = find_shape(slide, sid)
        if shape is None:
            act(role, f"型に図形 {sid} が無い")
            continue
        act(role, replace_picture(slide, shape, resolve_path(base, val), fit=fit,
                                  placeholder="外観写真（要差し替え）" if role == "exterior" else "間取り図（要差し替え）",
                                  name=f"{'外観' if role == 'exterior' else '間取り'}"))
    if not fl.get("keep_arrows"):
        n = 0
        for sid in lay.get("arrows") or []:
            s = find_shape(slide, sid)
            if s is not None:
                remove_shape(s)
                n += 1
        act("arrows", f"{n}本を外した（間取りと写真をつなぐ矢印は物件ごと。要るなら PowerPoint で引く）")

    # 3) 写真の枠（大きい5枠）と札
    photos = fl.get("photos") or {}
    for key, slot in (lay.get("photos") or {}).items():
        ph = photos.get(key) or {}
        pic = find_shape(slide, slot["pic"])
        cap = find_shape(slide, slot["caption"]) if slot.get("caption") else None
        if ph.get("path") == KEEP:
            act(f"photo {key}", "型のまま（@keep）")
        elif pic is not None:
            act(f"photo {key}", replace_picture(slide, pic, resolve_path(base, ph.get("path")),
                                                focus=ph.get("focus") or (0.5, 0.5), name=f"写真_{key}"))
        if cap is not None:
            set_lines(cap, [ph.get("caption") or "写真の説明（要確認）"])
    cards = fl.get("cards") or []
    for i, slot in enumerate(lay.get("cards") or []):
        cd = cards[i] if i < len(cards) else None
        shapes = [find_shape(slide, slot[k]) for k in ("frame", "pic", "label")]
        if cd is None:
            for s in shapes:
                if s is not None:
                    remove_shape(s)
            act(f"card {i + 1}", "facts に無いので外した")
            continue
        frame, pic, lab = shapes
        if cd.get("path") != KEEP and pic is not None:
            act(f"card {i + 1}", replace_picture(slide, pic, resolve_path(base, cd.get("path")),
                                                 name=f"写真札_{i + 1}"))
        if lab is not None:
            set_lines(lab, [cd.get("label") or UNKNOWN])

    # 4) 左欄: 型の左欄の文字を外し、facts から2列の文字枠で描き直す
    left = lay.get("left") or {}
    if left:
        x0, y0, x1, y1 = left["region_emu"]
        keep = set(int(s) for s in left.get("keep", []))
        n = 0
        for s in list(slide.shapes):
            if s.shape_id in keep or not s.has_text_frame or s.left is None:
                continue
            if x0 <= s.left < x1 and y0 <= s.top < y1:
                remove_shape(s)
                n += 1
        rows = left_rows(facts, float(left.get("value_limit", 19.5)))
        info = draw_left(slide, prs.slide_height, rows, left)
        act("left", f"型の文字 {n} 個を外し、{info['lines']} 行で描き直し（縮小 {info['scale']}）")
        log["left"] = info

    prs.save(str(out))
    log["unknown"] = unknown_fields(facts)
    log["out"] = str(out)
    return log


# ---------------------------------------------------------------- 点検（工程5）

def pptx_texts(path: Path) -> List[str]:
    from pptx import Presentation

    out: List[str] = []

    def walk(shapes: Iterable[Any]) -> None:
        for s in shapes:
            if s.shape_type == 6:  # group
                walk(s.shapes)
            elif s.has_text_frame and s.text_frame.text.strip():
                out.append(s.text_frame.text.strip())

    walk(Presentation(str(path)).slides[0].shapes)
    return out


def facts_strings(facts: Dict[str, Any]) -> List[str]:
    """facts から図面に出す文字（左欄の見出し・値、見出し類、写真の説明）。"""
    out: List[str] = []
    for label, items in left_rows(facts):
        out.append(label)
        for it in items:
            out.extend(it if isinstance(it, tuple) else [it])
    fl = facts.get("flyer") or {}
    out.append(show((facts.get("property") or {}).get("name")))
    for k in ("catch", "headline", "subcatch", "campaign", "bubble"):
        out.append("\n".join(as_lines(fl.get(k))).replace("\x0b", "\n"))
    d = fl.get("discount") or {}
    out += ["\n".join(as_lines(d.get("lead")))] + as_lines(d.get("lines"))
    out += [(v or {}).get("caption") or "" for v in (fl.get("photos") or {}).values()]
    out += [(c or {}).get("label") or "" for c in fl.get("cards") or []]
    return out


def residue(out_pptx: Path, type_pptx: Path, allow: Sequence[str] = (),
            facts: Optional[Dict[str, Any]] = None) -> List[str]:
    """出力に残った「型の文字」のうち、facts から作った文字と許可した飾りの文字以外。
    別の物件で作った時に、前の物件の文字が残っていないかを見る（同じ物件では空にならない）。"""
    def key(t: str) -> str:
        return re.sub(r"\s+", "", t)

    new = pptx_texts(out_pptx)
    old = {key(t) for t in pptx_texts(type_pptx)}
    ok = {key(a) for a in allow} | {key(t) for t in (facts_strings(facts) if facts else [])}
    return [t for t in new if key(t) in old and key(t) not in ok]


def bake_svg_rotation(slide: Any) -> None:
    """確認用だけ: LibreOffice は回転・反転した SVG 塗りの図形を PowerPoint と違って描く。絵に焼き込む。"""
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.opc.package import Part
    from pptx.opc.packuri import PackURI
    from pptx.oxml.ns import qn

    svg_tag = "{http://schemas.microsoft.com/office/drawing/2016/SVG/main}svgBlip"
    for count, shape in enumerate(list(slide.shapes)):
        el = shape._element
        xfrm = el.xpath("./p:spPr/a:xfrm")
        nodes = [e for e in el.iter() if e.tag == svg_tag]
        if not xfrm or not nodes:
            continue
        xfrm = xfrm[0]
        fh, fv = xfrm.get("flipH") == "1", xfrm.get("flipV") == "1"
        deg = int(xfrm.get("rot", 0)) / 60000
        if not (fh or fv or deg):
            continue
        part = slide.part.related_part(nodes[0].get(qn("r:embed")))
        text = part.blob.decode("utf-8", errors="replace")
        m = re.search(r"<svg\b[^>]*>", text)
        vb = re.search(r'viewBox="([^"]+)"', m.group(0)) if m else None
        if not vb:
            continue
        x0, y0, vw, vh = (float(v) for v in vb.group(1).replace(",", " ").split())
        body = text[m.end(): text.rindex("</svg>")]
        w, h = shape.width / 1000, shape.height / 1000
        c, s = abs(math.cos(math.radians(deg))), abs(math.sin(math.radians(deg)))
        bw, bh = w * c + h * s, w * s + h * c
        attrs = " ".join(re.findall(r'(?:xmlns(?::\w+)?|fill)="[^"]*"', m.group(0)))
        tf = (f"translate({bw / 2},{bh / 2}) rotate({deg}) "
              f"scale({(-1 if fh else 1) * w / vw},{(-1 if fv else 1) * h / vh}) "
              f"translate({-(x0 + vw / 2)},{-(y0 + vh / 2)})")
        blob = (f'<?xml version="1.0" encoding="UTF-8"?><svg {attrs} width="{bw / 100:.0f}" '
                f'height="{bh / 100:.0f}" viewBox="0 0 {bw} {bh}" preserveAspectRatio="none">'
                f'<g transform="{tf}">{body}</g></svg>').encode("utf-8")
        new = Part(PackURI(f"/ppt/media/preview_baked{count}.svg"), "image/svg+xml", part.package, blob)
        nodes[0].set(qn("r:embed"), slide.part.relate_to(new, RT.IMAGE))
        cx, cy = shape.left + shape.width / 2, shape.top + shape.height / 2
        for k in ("flipH", "flipV", "rot"):
            xfrm.attrib.pop(k, None)
        shape.width, shape.height = int(bw * 1000), int(bh * 1000)
        shape.left, shape.top = int(cx - shape.width / 2), int(cy - shape.height / 2)
        path = el.xpath(".//a:custGeom/a:pathLst/a:path")
        if path:
            W, H = shape.width, shape.height
            path[0].set("w", str(W))
            path[0].set("h", str(H))
            for pt, (x, y) in zip(path[0].findall(".//" + qn("a:pt")), [(0, 0), (W, 0), (W, H), (0, H), (0, 0)]):
                pt.set("x", str(x))
                pt.set("y", str(y))


def render_preview(pptx: Path, out_png: Path, layout: Optional[Dict[str, Any]] = None, width: int = 2000,
                   force: bool = False) -> Path:
    """LibreOffice で PDF → PNG（確認用。渡す PDF は松野さんが PowerPoint で出す）。"""
    from pptx import Presentation

    _check_new_file(out_png, force)
    if not Path(SOFFICE).exists():
        raise SystemExit(f"LibreOffice が無い: {SOFFICE}")
    layout = layout or {}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "preview.pptx"
        prs = Presentation(str(pptx))
        slide = prs.slides[int(layout.get("slide", 0))]
        bake_svg_rotation(slide)
        k = prs.slide_width / 2000
        for sid, dy in (layout.get("preview_shift_py") or {}).items():
            s = find_shape(slide, int(sid))
            if s is not None:
                s.top = s.top + int(dy * k)
        prs.save(str(tmp))
        subprocess.run([SOFFICE, "--headless", f"-env:UserInstallation=file://{td}/lo", "--convert-to", "pdf",
                        "--outdir", td, str(tmp)], check=True, capture_output=True, timeout=300)
        pdf = Path(td) / "preview.pdf"
        png = Path(td) / "preview.png"
        subprocess.run(["sips", "-s", "format", "png", "--resampleWidth", str(width), str(pdf), "--out", str(png)],
                       check=True, capture_output=True, timeout=120)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, out_png)
    return out_png


# ---------------------------------------------------------------- 周辺MAP

def facts_to_facilities(facts: Dict[str, Any], base: Path) -> Dict[str, Any]:
    """facts → shuhen_map_v2 の施設表。場所・分数・吹き出しは facts の値だけ（作らない）。"""
    p, m = facts.get("property") or {}, facts.get("map") or {}
    acc = []
    for a in facts.get("access") or []:
        label = a.get("map_label") or f"{show(a.get('line'))}「{show(a.get('station'))}」"
        acc.append({"line": label, "min": show(a.get("min"))})
    decor = []
    for d in m.get("decor") or []:
        d = dict(d)
        if d.get("image"):
            rp = resolve_path(base, d["image"])
            d["image"] = str(rp) if rp else d["image"]
        decor.append(d)
    fac = {
        "_note": "vacancy_flyer.py が facts.json から作った施設表（手で直すなら facts の方を直す）",
        "title": p.get("name") or UNKNOWN,
        "title_sub": m.get("title_sub") or "周辺MAP",
        "area_copy": m.get("area_copy") or "",
        "font": m.get("font") or "Zen Maru Gothic",
        "property": {"name": p.get("name") or UNKNOWN, "lat": p.get("lat"), "lng": p.get("lng"),
                     "coord_source": p.get("coord_source")},
        "access": acc,
        "places": m.get("places") or [],
        "decor": decor,
    }
    if m.get("assets_dir"):
        fac["assets_dir"] = m["assets_dir"]
    if p.get("lat") is None and p.get("address"):
        fac["property"]["address"] = p["address"]
    return fac


def build_map(facts_path: Path, out_dir: Path, *, force: bool = False, pbf: Optional[Path] = None) -> Dict[str, Any]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import shuhen_map_v2 as v2  # noqa: E402

    facts = load_json(facts_path)
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not force:
        raise SystemExit(f"出力フォルダが空でない（上書きしない）: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    fac = facts_to_facilities(facts, facts_path.parent)
    fac_path = out_dir / "facilities.json"
    fac_path.write_text(json.dumps(fac, ensure_ascii=False, indent=1), encoding="utf-8")
    return v2.build(fac_path, out_dir, pbf=pbf)


# ---------------------------------------------------------------- 前回図面から下書き（工程2の機械部分）

def extract_left(pptx: Path, layout: Dict[str, Any]) -> Dict[str, Any]:
    """前回図面の左欄（2列の文字枠）を読み、facts の下書きにする。読めない所は「要確認」。"""
    from pptx import Presentation

    prs = Presentation(str(pptx))
    slide = prs.slides[int(layout.get("slide", 0))]
    x0, y0, x1, y1 = (layout.get("left") or {}).get("region_emu", (0, 0, prs.slide_width * 0.26, prs.slide_height))
    boxes = []
    for s in slide.shapes:
        if s.has_text_frame and s.left is not None and x0 <= s.left < x1 and y0 <= s.top < y1:
            t = s.text_frame.text.strip()
            if t:
                boxes.append((s.top, s.left, t))
    boxes.sort()
    rows: Dict[float, List[Tuple[int, str]]] = {}
    for top, left, t in boxes:
        key = next((k for k in rows if abs(k - top) < 120000), top)
        rows.setdefault(key, []).append((left, t))
    labels = {"所在地", "交通", "建物", "設備", "ライフライン", "近隣施設", "募集条件", "駐輪場", "駐車場"}
    cur = None
    data: Dict[str, List[List[str]]] = {}
    for key in sorted(rows):
        cells = [t for _, t in sorted(rows[key])]
        if cells[0] in labels:
            cur = cells[0]
            cells = cells[1:]
        if cur and cells:
            data.setdefault(cur, []).append(cells)
    f = copy.deepcopy(FACTS_TEMPLATE)
    f["_note"] = f"前回図面 {pptx.name} の左欄から機械で起こした下書き。写真・見出し・地図は未記入（要確認）"

    def one(k: str) -> Optional[str]:
        v = data.get(k)
        return v[0][-1] if v else None

    f["property"]["address"] = one("所在地")
    f["access"] = []
    for cells in data.get("交通", []):
        m = re.match(r"(.+?)／(.+?)\s+(徒歩.+)$", cells[-1])
        f["access"].append({"line": m.group(1), "station": m.group(2), "min": m.group(3)} if m else
                           {"line": cells[-1], "station": None, "min": None})
    pairs = {c[0]: c[1] for c in data.get("建物", []) if len(c) == 2}
    f["building"] = {"layout": pairs.get("間取り"), "area": pairs.get("専有面積"), "structure": pairs.get("構造"),
                     "built": (pairs.get("築年") or "").removesuffix("築") or None, "status": pairs.get("現状")}
    eq = "".join(c[-1] for c in data.get("設備", []))
    f["equipment"] = [e for e in re.split(r"[、,]", eq) if e.strip()]
    f["lifeline"] = one("ライフライン")
    f["nearby"] = [c[-1] for c in data.get("近隣施設", [])]
    f["conditions"] = [{"label": c[0], "value": c[1]} for c in data.get("募集条件", []) if len(c) == 2]
    f["bike"], f["parking"] = one("駐輪場"), one("駐車場")
    f["sources"] = {"left": f"前回図面 {pptx.name}（左欄）"}
    return f


# ---------------------------------------------------------------- CLI

def _print(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="facts.json → 募集図面 pptx・周辺MAP（物件に依らない）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("template", help="空の facts.json を出す")
    e = sub.add_parser("extract", help="前回図面の左欄から facts の下書き")
    e.add_argument("--pptx", type=Path, required=True)
    e.add_argument("--layout", type=Path, required=True)
    c = sub.add_parser("check", help="「要確認」の一覧")
    c.add_argument("--facts", type=Path, required=True)
    for name in ("build", "all"):
        b = sub.add_parser(name)
        b.add_argument("--facts", type=Path, required=True)
        b.add_argument("--out", type=Path, required=True)
        b.add_argument("--type-pptx", type=Path)
        b.add_argument("--type-layout", type=Path)
        b.add_argument("--force", action="store_true", help="出力だけ上書き可（型・facts は書かない）")
        b.add_argument("--allow", nargs="*", default=None, help="残ってよい型の文字（飾り）")
    pv = sub.add_parser("preview")
    pv.add_argument("--pptx", type=Path, required=True)
    pv.add_argument("--layout", type=Path)
    pv.add_argument("--out", type=Path, required=True)
    pv.add_argument("--force", action="store_true")
    mp = sub.add_parser("map")
    mp.add_argument("--facts", type=Path, required=True)
    mp.add_argument("--out", type=Path, required=True)
    mp.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "template":
        _print(FACTS_TEMPLATE)
        return 0
    if a.cmd == "extract":
        _print(extract_left(a.pptx, load_json(a.layout)))
        return 0
    if a.cmd == "check":
        u = unknown_fields(load_json(a.facts))
        _print({"unknown": u, "count": len(u)})
        return 0
    if a.cmd == "preview":
        render_preview(a.pptx, a.out, load_json(a.layout) if a.layout else None, force=a.force)
        print(a.out)
        return 0
    if a.cmd == "map":
        rec = build_map(a.facts, a.out, force=a.force)
        _print({"out": str(a.out), "skipped": rec.get("skipped"), "font_note": rec.get("font_note")})
        return 0

    facts_path = a.facts.resolve()
    if a.cmd == "build":
        log = build_flyer(facts_path, a.out, type_pptx=a.type_pptx, type_layout=a.type_layout, force=a.force)
        _print(log)
        return 0
    # all: 出力フォルダに flyer.pptx・flyer_preview.png・map/・report.json
    out = Path(a.out)
    if out.exists() and any(out.iterdir()) and not a.force:
        raise SystemExit(f"出力フォルダが空でない（上書きしない）: {out}")
    out.mkdir(parents=True, exist_ok=True)
    facts = load_json(facts_path)
    log = build_flyer(facts_path, out / "flyer.pptx", type_pptx=a.type_pptx, type_layout=a.type_layout,
                      force=a.force)
    fl = facts.get("flyer") or {}
    tl = a.type_layout or resolve_path(facts_path.parent, fl.get("type_layout"))
    tp = a.type_pptx or resolve_path(facts_path.parent, fl.get("type_pptx"))
    lay = load_json(tl) if tl else {}
    allow = a.allow if a.allow is not None else lay.get("allow_texts", [])
    log["residue"] = residue(out / "flyer.pptx", tp, allow, facts)
    render_preview(out / "flyer.pptx", out / "flyer_preview.png", lay, force=a.force)
    try:
        rec = build_map(facts_path, out / "map", force=a.force)
        log["map"] = {"out": str(out / "map"), "skipped": rec.get("skipped"), "font_note": rec.get("font_note")}
    except SystemExit:
        raise
    except Exception as ex:  # 地図だけ失敗しても図面は残す（部分成功）
        log["map"] = {"error": f"{type(ex).__name__}: {ex}"}
    (out / "report.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    _print({k: log[k] for k in ("out", "unknown", "residue", "map") if k in log})
    return 0


if __name__ == "__main__":
    sys.exit(main())

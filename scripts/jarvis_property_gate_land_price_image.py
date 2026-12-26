#!/usr/bin/env python3
"""114 物件の一次判定：国税庁の路線価図・評価倍率表（画像だけの PDF）を文字読み取りで読む（2026-12-18・アイテム481）。

読むのは Mac に入っている文字読み取り（scripts/jarvis_pdf_ocr.swift）。AI も有料の API も使わない。Mac 以外では何もしない。

1. 倍率表   … 町名の行を探し、その町の「適用地域名」ごとに 宅地の倍率 のマスを読む。
              マスは幅を変えて2回読み、2回とも同じ値の時だけ採る（割れたら出さない）。
2. 路線価図 … 図をタイルに切って読み、道路の数字（例 46E＝4.6万円/㎡）・地番の小さな数字・町名の文字を拾う。
              図には緯度経度が無いので、物件の位置は「地番の文字」でしか合わせられない。
              a. 物件の地番の文字が、同じ町の所に見つかった → その文字に近い道路の数字を「候補」として出す
              b. 見つからない → その町の近くにある道路の数字の「幅」（最小〜最大）を出す
              どちらも画像から機械で読んだ値なので、必ず「画像から読み取り・要確認」と書く。
              本物の路線価としては扱わない（土地値の欄・判定・ふるい線に入れない）。

設定は config/kurashift_re_inquiry_auto.yaml の b_precheck.land_price.image。文字読み取りは ocr を差し替えられる（テストは読み取りをしない）。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Callable

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "sheet_scale": 10.66,       # 路線価図を読む時の拡大（1pt を何画素にするか）
    "sheet_tile": [1800, 1400],  # タイルの1辺とずらす幅（画素）
    "max_sheets": 6,            # 1物件で読む図の枚数の上限（1枚 15〜20秒）
    "lot_radius_pt": 60,        # 地番の文字からこの距離までの道路の数字を候補にする（図の pt）
    "min_town_prices": 3,       # 町の幅を出すのに要る道路の数字の本数
    "ratio_scale": 3.4,
    "ratio_max_pages": 40,
    "ratio_name_col_max": 0.22,     # 倍率表：町名の欄の右端（ページ幅に対する割合）
    "ratio_area_col": [0.23, 0.53],  # 倍率表：適用地域名の欄
    "ratio_takuchi_col": [0.596, 0.644],  # 倍率表：宅地の倍率の欄
}
SWIFT_SRC = Path(__file__).resolve().parent / "jarvis_pdf_ocr.swift"
PAGE_W, PAGE_H = 753.0, 581.0  # 路線価図の用紙（pt）。図ごとに読んだ値で上書きする
SOURCE = "国税庁 財産評価基準書"
Ocr = Callable[..., tuple[dict[str, Any], list[dict[str, Any]]]]


def nfkc(text: Any) -> str:
    return unicodedata.normalize("NFKC", str(text or ""))


def norm(text: Any) -> str:
    return re.sub(r"\s+", "", nfkc(text))


def merged_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if v is not None}}


# --- 文字読み取り（Mac） -------------------------------------------------------

def helper_binary(cache_dir: str | Path) -> tuple[Path | None, str]:
    """読み取りの道具（Swift）を1回だけ組み立てて置く。(場所, 使えない理由)。"""
    if sys.platform != "darwin":
        return None, "画像の読み取りは Mac でだけ動く"
    if not SWIFT_SRC.is_file():
        return None, "読み取りの道具（jarvis_pdf_ocr.swift）が無い"
    tag = hashlib.sha1(SWIFT_SRC.read_bytes()).hexdigest()[:10]
    out = Path(cache_dir).expanduser() / "bin" / f"jarvis_pdf_ocr_{tag}"
    if out.is_file():
        return out, ""
    swiftc = shutil.which("swiftc")
    if not swiftc:
        return None, "Mac に swiftc が無く、読み取りの道具を組み立てられない"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([swiftc, "-O", str(SWIFT_SRC), "-o", str(out)], capture_output=True, text=True, timeout=300)
    except Exception as e:
        return None, f"読み取りの道具を組み立てられなかった（{type(e).__name__}）"
    if r.returncode != 0 or not out.is_file():
        return None, "読み取りの道具を組み立てられなかった"
    return out, ""


def make_ocr(cache_dir: str | Path) -> tuple[Ocr | None, str]:
    """ocr(pdf, page, scale, tile=None, rects=None, key="") → (ページの情報, 読めた文字)。同じ読み取りは控えを使う。"""
    binary, why = helper_binary(cache_dir)
    if not binary:
        return None, why
    store = Path(cache_dir).expanduser() / "ocr"

    def ocr(pdf: bytes, page: int, scale: float, *, tile: list[int] | None = None, rects: list[list[float]] | None = None, key: str = "") -> tuple[dict[str, Any], list[dict[str, Any]]]:
        sig = hashlib.sha1(pdf + json.dumps([page, scale, tile, rects, binary.name]).encode()).hexdigest()[:20]
        hit = store / f"{sig}.json"
        if hit.is_file():
            try:
                d = json.loads(hit.read_text(encoding="utf-8"))
                return d["meta"], d["items"]
            except Exception:
                pass
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "in.pdf"
            f.write_bytes(pdf)
            cmd = [str(binary), str(f), str(page), f"{scale:g}"]
            if tile:
                cmd += ["--tile", str(int(tile[0])), str(int(tile[1]))]
            if rects:
                cmd += ["--rect"] + [",".join(f"{v:.5f}" for v in r) for r in rects]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            except Exception:
                return {}, []
        if r.returncode != 0:
            return {}, []
        rows = []
        for ln in r.stdout.splitlines():
            try:
                rows.append(json.loads(ln))
            except ValueError:
                continue
        meta = rows[0] if rows and "page_count" in rows[0] else {}
        items = [x for x in rows if "t" in x]
        if meta:
            try:
                store.mkdir(parents=True, exist_ok=True)
                hit.write_text(json.dumps({"meta": meta, "items": items, "key": key}, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        return meta, items

    return ocr, ""


# --- 倍率表 -------------------------------------------------------------------

def town_candidates(town: str) -> list[str]:
    """所在の町の部分（「小信中島字郷北」「久々利1601-1」）→ 倍率表で探す名前の候補（長い順）。"""
    t = norm(town)
    base = re.sub(r"[\d\-－‐番地号の他筆外]+.*$", "", t)
    out = [base]
    if "字" in base[1:]:
        out.append(base[: base.index("字", 1)])
    return [x for i, x in enumerate(out) if len(x) >= 2 and x not in out[:i]]


def _table_name(text: str) -> list[str]:
    """町名の欄の文字。頭に音順のかな（「い石井」「お 大森」）が付くことがある。"""
    t = norm(text)
    out = [t]
    if len(t) >= 3 and not re.match(r"[一-龥々0-9]", t):  # かな、または「く」を「〈」と読んだ記号
        out.append(t[1:])
    return out


def _name_hit(text: str, cand: str) -> bool:
    for t in _table_name(text):
        if t == cand or re.fullmatch(re.escape(cand) + r"\d+([~〜～・,、\-]\d+)*丁目", t):
            return True
    return False


def ratio_rows(items: list[dict[str, Any]], cands: list[str], cfg: dict[str, Any]) -> tuple[str, list[dict[str, Any]], bool]:
    """1ページ分の文字から、町の行にある「適用地域名」を並べる。(当たった町名, 行, ページの最後まで続くか)。"""
    c = merged_config(cfg)
    names = sorted((i for i in items if i["x"] < c["ratio_name_col_max"] and i["y"] > 0.135 and len(norm(i["t"])) >= 2), key=lambda i: i["y"])
    for cand in cands:
        for k, n in enumerate(names):
            if not _name_hit(n["t"], cand):
                continue
            y0 = n["y"] - 0.006
            last = k + 1 >= len(names)
            y1 = 0.95 if last else names[k + 1]["y"] - 0.006
            a0, a1 = c["ratio_area_col"]
            rows: list[dict[str, Any]] = []
            for a in sorted((i for i in items if a0 <= i["x"] < a1 and y0 <= i["y"] < y1), key=lambda i: i["y"]):
                t = norm(a["t"])
                if rows and len(t) <= 2 and a["y"] - rows[-1]["y"] < 0.022:
                    rows[-1]["area"] += t  # 2行に折れた地域名の続き（…定められている地／域）
                    continue
                rows.append({"area": t, "y": a["y"], "h": a["h"]})
            return cand, rows, last
    return "", [], False


def parse_ratio_cell(texts: list[str]) -> str:
    """宅地のマスの文字 → "1.1"／"路線"／"比準"／"個別"／""（読めない・空）。"""
    for raw in texts:
        t = norm(raw)
        m = re.match(r"^(\d{1,2}\.\d)(?!\d)", t)
        if m and 1.0 <= float(m.group(1)) <= 5.0:
            return m.group(1)
        for word in ("路線", "比準", "個別"):
            if word in t:
                return word
    return ""


def read_ratio(pdf: bytes, town: str, *, ocr: Ocr, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """倍率表の PDF から、町の宅地の倍率を読む。2回読んで同じ値だった行だけ返す。"""
    c = merged_config(cfg)
    cands = town_candidates(town)
    out: dict[str, Any] = {"ok": False, "town": "", "rows": [], "why": "", "page": None}
    if not cands:
        out["why"] = "所在に町名が無い"
        return out
    pages = 1
    p = 0
    while p < min(pages, int(c["ratio_max_pages"])):
        meta, items = ocr(pdf, p, float(c["ratio_scale"]), key=f"ratio:{p}")
        if not meta:
            out["why"] = "倍率表を読めなかった"
            return out
        pages = int(meta.get("page_count") or 1)
        name, rows, to_end = ratio_rows(items, cands, c)
        if name:
            x0, x1 = c["ratio_takuchi_col"]
            rects: list[list[float]] = []
            for r in rows:  # 同じマスを、上下の余白を変えて2回読む
                rects.append([x0, r["y"] - 0.004, x1 - x0, r["h"] + 0.008])
                rects.append([x0 + 0.002, r["y"] - 0.007, x1 - x0 - 0.004, r["h"] + 0.014])
            _, cells = ocr(pdf, p, float(c["ratio_scale"]), rects=rects, key=f"ratio:{p}:cells") if rects else ({}, [])
            got: list[dict[str, Any]] = []
            for n, r in enumerate(rows):
                a = parse_ratio_cell([x["t"] for x in cells if x.get("r") == n * 2])
                b = parse_ratio_cell([x["t"] for x in cells if x.get("r") == n * 2 + 1])
                got.append({"area": r["area"], "value": a if a and a == b else "", "split": bool(a or b) and a != b})
            out.update(ok=any(g["value"] for g in got), town=name, rows=got, page=p + 1, to_page_end=to_end)
            if not out["ok"]:
                out["why"] = "町の行は見つかったが、宅地の倍率を2回とも同じに読めなかった"
            return out
        p += 1
    out["why"] = f"倍率表（{pages}ページ）に「{cands[0]}」の行が見つからなかった"
    return out


def ratio_values(rr: dict[str, Any]) -> list[str]:
    """読めた宅地の倍率（数字だけ・重なりを除く）。"""
    vals: list[str] = []
    for r in rr.get("rows") or []:
        v = r.get("value") or ""
        if re.fullmatch(r"\d+\.\d", v) and v not in vals:
            vals.append(v)
    return vals


def ratio_line(rr: dict[str, Any], year: str, url: str) -> str:
    """カードの行。倍率が読めた時だけ。"""
    vals = ratio_values(rr)
    if not vals:
        return ""
    rows = [r for r in rr["rows"] if r.get("value")]
    if len(vals) == 1:
        head = f"宅地 {vals[0]}倍。土地値＝固定資産税評価額×{vals[0]}倍"
    else:
        head = "宅地 " + "／".join(f"{r['area']} {r['value']}倍" for r in rows if re.fullmatch(r"\d+\.\d", r["value"])) + "。土地値＝固定資産税評価額×倍率"
    notes = []
    if any(r["value"] == "路線" for r in rows):
        notes.append("町の一部は路線価地域")
    if any(r.get("split") for r in rr["rows"]):
        notes.append("読み取りが割れて出していない行がある")
    tail = f"（{'・'.join(notes)}）" if notes else ""
    return (
        f"• 倍率（画像から読み取り・要確認）：{head}{tail}。評価額は紹介元へ確認"
        f"〔{SOURCE} 評価倍率表 {year}「{rr['town']}」{rr['page']}ページ {url}〕"
    )


# --- 路線価図 -----------------------------------------------------------------

PRICE_RE = re.compile(r"^[\-－ー―~←→]*(\d{2,4})([A-G])[\-－ー―~←→]*$")
LOT_RE = re.compile(r"^\d{1,4}(-\d{1,3})?$")


def lot_of(town: str) -> str:
    """所在の町の部分から地番（「296-1」「356-7」）。無ければ ""。"""
    m = re.search(r"(\d{1,4})(?:番地?(\d{1,3})?|[\-－‐の](\d{1,3}))?", norm(town))
    if not m:
        return ""
    branch = m.group(2) or m.group(3)
    return m.group(1) + (f"-{branch}" if branch else "")


def _town_key(text: str) -> str:
    return re.sub(r"丁目$", "", norm(text))


def classify_sheet(items: list[dict[str, Any]], town_names: set[str], meta: dict[str, Any] | None = None) -> dict[str, list[dict[str, Any]]]:
    """1枚の図の文字を、町名・道路の数字・地番に分ける。位置は図の pt。重なったタイルの二重読みは1つにする。"""
    w = float((meta or {}).get("w") or PAGE_W)
    h = float((meta or {}).get("h") or PAGE_H)
    out: dict[str, list[dict[str, Any]]] = {"towns": [], "prices": [], "lots": []}

    def add(kind: str, row: dict[str, Any]) -> None:
        for o in out[kind]:
            if o["t"] == row["t"] and math.hypot(o["x"] - row["x"], o["y"] - row["y"]) < 10:
                return
        out[kind].append(row)

    for i in items:
        if i["y"] < 0.14:  # 図の上の凡例・図の番号
            continue
        t = norm(i["t"])
        pos = {"x": (i["x"] + i["w"] / 2) * w, "y": (i["y"] + i["h"] / 2) * h}
        m = PRICE_RE.match(t)
        if m and float(i.get("c") or 0) >= 0.5:
            add("prices", {"t": m.group(1) + m.group(2), "sen": int(m.group(1)), **pos})
        elif LOT_RE.match(t) and i["h"] < 0.009:
            add("lots", {"t": t, **pos})
        elif _town_key(t) in town_names and i["h"] >= 0.009:  # 小さい字は交差点の名前
            add("towns", {"t": _town_key(t), **pos})
    return out


def _nearest_town(pt: dict[str, Any], towns: list[dict[str, Any]]) -> str:
    if not towns:
        return ""
    return min(towns, key=lambda t: math.hypot(t["x"] - pt["x"], t["y"] - pt["y"]))["t"]


def read_route(sheets: list[tuple[str, dict[str, list[dict[str, Any]]]]], town: str, lot: str, *, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """読んだ図から、a. 地番の文字に近い道路の数字（候補）、b. 町の近くの道路の数字の幅 を出す。"""
    c = merged_config(cfg)
    key = _town_key(town)
    out: dict[str, Any] = {"lot": None, "town_range": None, "why": [], "sheets": [s for s, _ in sheets]}
    town_prices: list[int] = []
    hits: list[dict[str, Any]] = []
    seen_town = False
    for sheet, d in sheets:
        if any(t["t"] == key for t in d["towns"]):
            seen_town = True
        for p in d["prices"]:
            if _nearest_town(p, d["towns"]) == key:
                town_prices.append(p["sen"])
        if not lot:
            continue
        main = lot.split("-")[0]
        for lt in d["lots"]:
            if lt["t"] not in (lot, main) or _nearest_town(lt, d["towns"]) != key:
                continue
            near = sorted(
                ((math.hypot(p["x"] - lt["x"], p["y"] - lt["y"]), p["sen"]) for p in d["prices"]),
                key=lambda x: x[0],
            )
            near = [(round(dist), sen) for dist, sen in near if dist <= float(c["lot_radius_pt"])]
            if near:
                hits.append({"sheet": sheet, "label": lt["t"], "exact": lt["t"] == lot, "near": near})
    if not seen_town:
        out["why"].append(f"図に「{key}」の町名の文字を読めず、どの数字がこの町の物か決められない")
        return out
    exact = [x for x in hits if x["exact"]] or hits
    if len(exact) == 1:
        hit = exact[0]
        out["lot"] = {
            "sheet": hit["sheet"], "label": hit["label"], "exact": hit["exact"],
            "nearest_sen": hit["near"][0][1], "others_sen": sorted({sen for _, sen in hit["near"][1:] if sen != hit["near"][0][1]}),
        }
    elif len(exact) > 1:
        out["why"].append(f"地番「{lot}」の文字が図の {len(exact)}か所にあり、1つに決められない")
    elif lot:
        out["why"].append(f"地番「{lot}」の文字が「{key}」の所に見つからない（図に書かれていない地番が多い）")
    else:
        out["why"].append("所在に地番が無く、図の中の位置を決められない")
    if len(town_prices) >= int(c["min_town_prices"]):
        out["town_range"] = {
            "min_sen": min(town_prices), "max_sen": max(town_prices),
            "median_sen": int(statistics.median(town_prices)), "n": len(town_prices),
        }
    else:
        out["why"].append(f"「{key}」の近くで読めた道路の数字が {len(town_prices)}本だけで、幅を出さない")
    return out


def _man(sen: int) -> str:
    return f"{sen / 10:g}"


def route_lines(rt: dict[str, Any], town: str, year: str, url: str, land_m2: float | None, price_man: float | None) -> tuple[list[str], dict[str, Any]]:
    """カードの行と、土地値の目安（画像から読んだ値）。"""
    lines: list[str] = []
    est: dict[str, Any] = {}
    key = _town_key(town)

    def value(sen: int) -> tuple[int, int] | None:
        if not (land_m2 and price_man):
            return None
        v = sen / 10 * land_m2
        return round(v), round(v / price_man * 100)

    lot = rt.get("lot")
    if lot:
        v = value(lot["nearest_sen"])
        tail = f" → 土地値 約{v[0]:,}万円（価格の{v[1]}%）" if v else ""
        other = f"（ほかに近い道路 {'・'.join(_man(s) for s in lot['others_sen'])}万円/㎡）" if lot["others_sen"] else ""
        branch = "" if lot["exact"] else "（枝番の無い同じ番号の文字）"
        lines.append(
            f"• 路線価（画像から読み取り・要確認）：地番「{lot['label']}」の文字{branch}に最も近い道路 {_man(lot['nearest_sen'])}万円/㎡{other}{tail}"
            f"〔{SOURCE} 路線価図 {year} {lot['sheet']}。図の文字を機械で読んだ値。どの道路に面するかは図で確認 {url}〕"
        )
        if v:
            est = {"kind": "lot", "m2_man": lot["nearest_sen"] / 10, "value_man": v[0], "ratio_pct": v[1]}
    tr = rt.get("town_range")
    if tr:
        lo, hi = value(tr["min_sen"]), value(tr["max_sen"])
        tail = ""
        if lo and hi:
            tail = f" → 土地値 約{lo[0]:,}〜{hi[0]:,}万円（価格の{lo[1]}〜{hi[1]}%）"
            if not est:
                est = {"kind": "town_range", "value_min_man": lo[0], "value_max_man": hi[0], "ratio_min_pct": lo[1], "ratio_max_pct": hi[1]}
        why = "" if lot else "。前面道路は決められない（" + "／".join(rt.get("why") or []) + "）"
        lines.append(
            f"• 路線価の幅（画像から読み取り・要確認）：「{key}」の近くの道路 {_man(tr['min_sen'])}〜{_man(tr['max_sen'])}万円/㎡"
            f"（中央 {_man(tr['median_sen'])}・{tr['n']}本）{tail}"
            f"〔{SOURCE} 路線価図 {year} {'・'.join(rt['sheets'])}。図の文字を機械で読んだ値{why} {url}〕"
        )
    return lines, est


def read_route_from_pdfs(pdfs: list[tuple[str, bytes]], town: str, lot: str, town_names: set[str], *, ocr: Ocr, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """図の PDF を読んで read_route まで。"""
    c = merged_config(cfg)
    sheets: list[tuple[str, dict[str, list[dict[str, Any]]]]] = []
    failed = 0
    for sheet, pdf in pdfs[: int(c["max_sheets"])]:
        meta, items = ocr(pdf, 0, float(c["sheet_scale"]), tile=list(c["sheet_tile"]), key=f"sheet:{sheet}")
        if not meta:
            failed += 1
            continue
        sheets.append((sheet, classify_sheet(items, town_names, meta)))
    if not sheets:
        return {"lot": None, "town_range": None, "why": ["路線価図を読めなかった"], "sheets": []}
    rt = read_route(sheets, town, lot, cfg=c)
    if failed:
        rt["why"].append(f"図 {failed}枚は読めなかった")
    if len(pdfs) > int(c["max_sheets"]):
        rt["why"].append(f"図が {len(pdfs)}枚あり、先の {c['max_sheets']}枚だけ読んだ")
    return rt

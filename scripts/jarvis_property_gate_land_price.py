#!/usr/bin/env python3
"""114 物件の一次判定：所在から「路線価地域か倍率地域か」と「路線価の目安」を引く（2026-12-18・アイテム481）。

取り方（調べて比べた結果。詳しくは 114 の flow.md「P7 土地値」）:
  1. 国税庁 財産評価基準書（路線価図・評価倍率表）… 町名の索引は文字で読める。
     索引に町名があれば路線価地域、無ければ倍率地域（国税庁の索引ページの注意書きどおり）。
     路線価図そのものは画像（PDF の中身が絵）で、数字は自動で読めない → 図の場所だけ出す。
  2. 国土数値情報（国土交通省）の地価公示・都道府県地価調査 … 無料・鍵なし・出典を書けば使える。
     最寄りの地点の価格 ×0.8 を「路線価の目安」として出す（路線価は公示価格の8割程度が目途）。
     これは本物の路線価ではないので、必ず「目安」と書き、年・出典・地点までの距離を付ける。
  使わない物: 全国地価マップ（人が同意ボタンを押して見る画面で、機械向けの口が公開されていない）、
              不動産情報ライブラリ API（登録と鍵が要る。中身は 2 と同じ地価公示で、一覧に路線価は見当たらない）。

個別の設定（見る県・年・距離・掛け目）は config/kurashift_re_inquiry_auto.yaml の b_precheck.land_price の1か所。
通信は getter（requests.get と同じ形）を差し替えられる。テストは通信しない。
"""
from __future__ import annotations

import io
import json
import math
import re
import time
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "nta_base": "https://www.rosenka.nta.go.jp",
    "nta_year_dir": "",  # 空＝トップページから最新の年分を選ぶ
    "prefectures": {
        "岐阜県": {"nta": "nagoya/gifu", "code": "21"},
        "愛知県": {"nta": "nagoya/aichi", "code": "23"},
        "三重県": {"nta": "nagoya/mie", "code": "24"},
    },
    "public_price": {
        "enabled": True,
        "year": "",  # 空＝今年、無ければ前年の版
        "max_distance_m": 1000,
        "rosenka_factor": 0.8,
        "sources": [
            {
                "name": "地価公示",
                "url": "https://nlftp.mlit.go.jp/ksj/gml/data/L01/L01-{yy}/L01-{yy}_{code}_GML.zip",
                "price": "L01_008", "year": "L01_007", "address": "L01_025", "use": "L01_028",
            },
            {
                "name": "都道府県地価調査",
                "url": "https://nlftp.mlit.go.jp/ksj/gml/data/L02/L02-{yy}/L02-{yy}_{code}_GML.zip",
                "price": "L02_006", "year": "L02_005", "address": "L02_022", "use": "L02_025",
            },
        ],
    },
    "cache_dir": "~/.jarvis_state/114/land_price_cache",
    "cache_days": 30,
}
PUBLIC_PRICE_CREDIT = "国土数値情報（国土交通省）を加工"
NTA_CREDIT = "国税庁 財産評価基準書"


def nfkc(text: Any) -> str:
    return unicodedata.normalize("NFKC", str(text or ""))


def merged_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """設定ファイルの値を既定に重ねる（書いていない項目は既定）。"""
    c = dict(DEFAULTS)
    for k, v in (cfg or {}).items():
        if k == "public_price" and isinstance(v, dict):
            c[k] = {**DEFAULTS["public_price"], **v}
        elif v is not None:
            c[k] = v
    return c


# --- 通信と控え ---------------------------------------------------------------

class Fetcher:
    """同じページ・同じデータを何度も取りに行かないための控え付きの取り口。"""

    def __init__(self, getter: Callable[..., Any] | None = None, cache_dir: str | Path | None = None, cache_days: int = 30):
        self.getter = getter
        self.dir = Path(cache_dir).expanduser() if cache_dir else None
        self.max_age = cache_days * 86400

    def _path(self, url: str) -> Path | None:
        if not self.dir:
            return None
        return self.dir / re.sub(r"[^A-Za-z0-9._-]+", "_", url.split("://", 1)[-1])[-180:]

    def get(self, url: str) -> bytes | None:
        """本文（バイト列）。取れなければ None。404 も None。"""
        p = self._path(url)
        if p and p.exists() and time.time() - p.stat().st_mtime < self.max_age:
            return p.read_bytes()
        try:
            getter = self.getter
            if getter is None:
                import requests

                getter = requests.get
            r = getter(url, timeout=30)
            if getattr(r, "status_code", 200) != 200:
                return None
            body = r.content
        except Exception:
            return None
        if p and body:
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(body)
            except OSError:
                pass
        return body

    def text(self, url: str, encoding: str = "cp932") -> str:
        b = self.get(url)
        return b.decode(encoding, "replace") if b else ""


# --- 所在の分解 ---------------------------------------------------------------

def split_location(location: str, prefectures: dict[str, Any]) -> tuple[str, str]:
    """(県名, 県より後ろ)。県が設定に無ければ ("", …)。"""
    t = re.sub(r"\s+", "", nfkc(location))
    t = re.sub(r"[（(].*$", "", t)
    for pref in prefectures:
        if t.startswith(pref):
            return pref, t[len(pref):]
    return "", t


def town_part(rest: str) -> str:
    """市区町村より後ろを、索引と比べやすい形にする（大字・字を外し、丁目は数字に）。"""
    t = re.sub(r"^大字", "", rest)
    kan = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}
    t = re.sub(r"([一二三四五六七八九])丁目", lambda m: kan[m.group(1)] + "丁目", t)
    t = re.sub(r"(\d+)丁目", r"\1-", t)  # 「2丁目3-4」を「23-4」にしない
    return t.rstrip("-")


def _links(html: str, pattern: str) -> list[tuple[str, str]]:
    return [(h, nfkc(re.sub(r"<[^>]+>", "", n)).strip()) for h, n in re.findall(pattern, html)]


def match_city(rest: str, cities: list[tuple[str, str]]) -> tuple[str, str, str]:
    """(ページ, 市区町村名, その後ろ)。国税庁の一覧は「一宮市」「中区」「笠松町」の形（郡・政令市の名は付かない）。"""
    best: tuple[str, str, str] = ("", "", "")
    for href, name in cities:
        if not name:
            continue
        m = re.match(r"(?:.{1,6}?[市郡])?" + re.escape(name), rest)
        if m and len(name) > len(best[1]):
            best = (href, name, rest[m.end():])
    return best


def parse_town_index(html: str) -> dict[str, list[str]]:
    """路線価図の町名の索引 → {町名: [図の番号…]}。町名の無い行は前の町の続き。"""
    out: dict[str, list[str]] = {}
    cur = ""
    for row in re.findall(r"<tr>(.*?)</tr>", html, flags=re.S):
        pages = re.findall(r'href="html/(\d+)f\.htm"', row)
        if not pages:
            continue
        ths = [nfkc(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<th[^>]*>(.*?)</th>", row, flags=re.S)]
        name = ths[-1] if ths else ""
        if name:
            cur = name
        if cur:
            out.setdefault(cur, [])
            out[cur] += [p for p in pages if p not in out[cur]]
    return out


def match_town(town: str, index: dict[str, list[str]]) -> tuple[str, list[str]]:
    """所在の町名に当たる索引の行。(索引の町名, 図の番号)。無ければ ("", [])。"""
    if not town:
        return "", []
    for name in sorted(index, key=len, reverse=True):
        for cand in {name, re.sub(r"町$", "", name) if len(name) > 2 else name}:
            if not town.startswith(cand):
                continue
            nxt = town[len(cand):len(cand) + 1]
            if cand[-1].isdigit() and nxt.isdigit():
                continue  # 「広見1」を「広見12-3」に当てない
            if cand != name and nxt and not re.match(r"[\d\-－‐番]", nxt):
                continue  # 「町」を外した形は、すぐ後ろが番地の時だけ（「大野町」を「大野台」に当てない）
            return name, index[name]
    # 「禅台寺」だけで丁目が無い → 「禅台寺1」〜の図をまとめて返す
    base = re.sub(r"[\d\-－‐番地号の]+.*$", "", town)
    if len(base) >= 2:
        pages: list[str] = []
        hit = [n for n in index if re.fullmatch(re.escape(base) + r"\d+", n)]
        for n in hit:
            pages += [p for p in index[n] if p not in pages]
        if hit:
            return f"{base}（丁目不明）", pages
    return "", []


# --- 国税庁：路線価地域か倍率地域か ----------------------------------------------

def latest_year_dir(fx: Fetcher, base: str) -> str:
    """国税庁のトップページにある一番新しい年分のフォルダ（main_r08 など）。"""
    html = fx.text(f"{base}/index.htm") or fx.text(f"{base}/")
    dirs = set(re.findall(r"main_([hr])(\d{2})/", html))
    if not dirs:
        return ""
    era, num = max(dirs, key=lambda x: (x[0] == "r", int(x[1])))
    return f"main_{era}{num}"


def year_label(year_dir: str) -> str:
    m = re.fullmatch(r"main_([hr])(\d{2})", year_dir or "")
    if not m:
        return ""
    return f"{'令和' if m.group(1) == 'r' else '平成'}{int(m.group(2))}年分"


def nta_area(location: str, cfg: dict[str, Any], fx: Fetcher) -> dict[str, Any]:
    """所在の町が路線価地域か倍率地域か。area: rosenka / bairitsu / unknown。"""
    out: dict[str, Any] = {"area": "unknown", "why": "", "year": "", "town": "", "sheets": 0, "index_url": "", "ratio_url": ""}
    pref, rest = split_location(location, cfg["prefectures"])
    if not pref:
        out["why"] = "この県は設定（見る県）に入っていない"
        return out
    base = str(cfg["nta_base"]).rstrip("/")
    ydir = str(cfg.get("nta_year_dir") or "") or latest_year_dir(fx, base)
    if not ydir:
        out["why"] = "国税庁の路線価図のページに届かなかった"
        return out
    out["year"] = year_label(ydir)
    root = f"{base}/{ydir}/{cfg['prefectures'][pref]['nta']}"
    price_cities = _links(fx.text(f"{root}/prices/city_frm.htm"), r'<a href="([a-z0-9]+fr\.htm)"[^>]*>(.*?)</a>')
    ratio_cities = _links(fx.text(f"{root}/ratios/city_frm.htm"), r'<a href="(html/[a-z0-9]+rf\.htm)"[^>]*>(.*?)</a>')
    if not price_cities and not ratio_cities:
        out["why"] = "国税庁の市区町村の一覧を読めなかった"
        return out
    r_href, r_name, r_rest = match_city(rest, ratio_cities)
    if r_href:
        out["ratio_url"] = f"{root}/ratios/{r_href}"
        out["ratio_pdf"] = f"{root}/ratios/" + re.sub(r"html/(\w+)rf\.htm$", r"pdf/\1rt.pdf", r_href)
    out["rest"] = town_part((match_city(rest, price_cities + ratio_cities))[2])  # 市区町村より後ろ（地番つき）
    p_href, p_name, p_rest = match_city(rest, price_cities)
    if not p_href:
        if r_href:
            out.update(area="bairitsu", town=r_name, why=f"「{r_name}」は路線価図の一覧に無い（市町村の全域が倍率地域）")
        else:
            out["why"] = "市区町村の名前が国税庁の一覧と合わなかった"
        return out
    out["index_url"] = f"{root}/prices/{p_href}"
    index = parse_town_index(fx.text(out["index_url"]))
    if not index:
        out["why"] = f"「{p_name}」の町名の索引を読めなかった"
        return out
    town = town_part(p_rest)
    if len(re.sub(r"[\d\-－‐番地号の]+.*$", "", town)) < 2:
        out["why"] = "所在に町名が無く、索引と比べられない"
        return out
    name, pages = match_town(town, index)
    if name:
        out.update(area="rosenka", town=name, sheets=len(pages))
        out["sheet_pdfs"] = [[pg, f"{root}/prices/pdf/{pg}.pdf"] for pg in pages]
        out["town_names"] = sorted(index)
    else:
        short = re.sub(r"[\d\-－‐番地号の]+.*$", "", town)[:12]
        if r_href:
            out.update(area="bairitsu", town=short, why=f"路線価図の町名の索引に「{short}」が無い")
        else:  # 倍率表の無い市＝全域が路線価地域のはず。索引と所在の書き方が違うだけと見て、決めつけない
            out.update(town=short, why=f"路線価図の町名の索引に「{short}」が見つからない（この市に倍率表は無く、書き方の違いと思われる）")
    return out


# --- 国土数値情報：最寄りの地価公示・地価調査 --------------------------------------

def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(a))


def parse_points(zip_bytes: bytes, src: dict[str, Any]) -> list[dict[str, Any]]:
    """ダウンロードした束（zip の中の geojson）→ 地点の一覧。項目の並びが変わっていたら空。"""
    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
        name = next(n for n in z.namelist() if n.lower().endswith(".geojson"))
        raw = z.read(name)
        try:
            data = json.loads(raw.decode("utf-8"))
        except UnicodeDecodeError:
            data = json.loads(raw.decode("cp932"))
    except Exception:
        return []
    pts: list[dict[str, Any]] = []
    for f in data.get("features") or []:
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or []
        price, addr, year = p.get(src["price"]), p.get(src["address"]), p.get(src["year"])
        # 項目の並びが年で変わった時に、別の数字を価格として読まないための確かめ
        if not (isinstance(price, (int, float)) and price > 0 and isinstance(addr, str) and re.search(r"[都道府県]", addr)):
            continue
        if not (isinstance(year, int) and 2000 < year < 2100 and len(g) >= 2):
            continue
        pts.append({
            "kind": src["name"], "price_m2": int(price), "year": year,
            "address": re.sub(r"\s+", "", nfkc(addr)), "use": nfkc(p.get(src.get("use", "")) or ""),
            "lat": float(g[1]), "lon": float(g[0]),
        })
    return pts


def public_points(pref_code: str, cfg: dict[str, Any], fx: Fetcher, *, today: datetime | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """県の地価公示・地価調査の地点。(地点, 取れなかった理由)。新しい年の版が無ければ前年の版。"""
    pp = cfg["public_price"]
    y0 = int(str(pp.get("year") or (today or datetime.now()).year)[-2:])
    pts: list[dict[str, Any]] = []
    missed: list[str] = []
    for src in pp.get("sources") or []:
        got: list[dict[str, Any]] = []
        for yy in (y0, y0 - 1):
            body = fx.get(str(src["url"]).format(yy=f"{yy:02d}", code=pref_code))
            got = parse_points(body, src) if body else []
            if got:
                break
        if got:
            pts += got
        else:
            missed.append(f"{src['name']}のデータを読めなかった")
    return pts, missed


def nearest_point(lat: float, lon: float, pts: list[dict[str, Any]], max_m: float) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for p in pts:
        d = distance_m(lat, lon, p["lat"], p["lon"])
        if d <= max_m and (best is None or d < best["distance_m"]):
            best = {**p, "distance_m": round(d)}
    return best


# --- まとめ -------------------------------------------------------------------

def lookup(
    location: str,
    pt: tuple[float, float] | None,
    *,
    cfg: dict[str, Any] | None = None,
    getter: Callable[..., Any] | None = None,
    use_cache: bool = True,
    today: datetime | None = None,
) -> dict[str, Any]:
    """所在（と地点）から、路線価地域／倍率地域と、最寄りの公的な地価からの目安を返す。値を作らない。"""
    c = merged_config(cfg)
    fx = Fetcher(getter, c["cache_dir"] if use_cache else None, int(c.get("cache_days") or 30))
    out: dict[str, Any] = {"nta": nta_area(location, c, fx), "nearest": None, "est_m2_man": None, "tried": []}
    if out["nta"]["area"] == "unknown":
        out["tried"].append(f"路線価地域か倍率地域か：{out['nta']['why']}")
    pp = c["public_price"]
    pref, _ = split_location(location, c["prefectures"])
    if not pp.get("enabled", True) or not pref:
        return out
    if not pt:
        out["tried"].append("最寄りの地価公示：地点が決まらず探せない")
        return out
    pts, missed = public_points(str(c["prefectures"][pref]["code"]), c, fx, today=today)
    out["tried"] += [f"最寄りの地価公示：{m}" for m in missed]
    max_m = float(pp.get("max_distance_m") or 1000)
    near = nearest_point(pt[0], pt[1], pts, max_m)
    if near:
        factor = float(pp.get("rosenka_factor") or 0.8)
        out["nearest"] = {k: near[k] for k in ("kind", "price_m2", "year", "address", "use", "distance_m")}
        out["factor"] = factor
        out["est_m2_man"] = round(near["price_m2"] * factor / 10000, 2)
    elif pts:
        out["tried"].append(f"最寄りの地価公示：{max_m:g}m 以内に地価公示・地価調査の地点が無い（目安を出さない）")
    return out


def estimate_lines(lp: dict[str, Any], land_m2: float | None, price_man: float | None) -> tuple[list[str], dict[str, Any]]:
    """カードと判断ページに出す行と、土地値の目安。本物の路線価ではないことを行の中に書く。"""
    nta = lp.get("nta") or {}
    year = nta.get("year") or ""
    lines: list[str] = []
    est: dict[str, Any] = {}
    near = lp.get("nearest")
    m2 = lp.get("est_m2_man")
    if near and m2:
        tail = ""
        if land_m2 and price_man:
            val = m2 * land_m2
            est = {"m2_man": m2, "value_man": round(val), "ratio_pct": round(val / price_man * 100)}
            tail = f" → 土地値の目安 約{est['value_man']:,}万円（価格の{est['ratio_pct']}%）"
        use = f"・{near['use']}" if near.get("use") else ""
        spot = re.sub(r"^.{2,3}?[都道府県]", "", near.get("address") or "")
        spot = re.sub(r"[\d\-番地外号の]+$", "", spot)
        use = (f"「{spot}」" if spot else "") + use
        if near.get("use") and "住宅" not in near["use"]:
            use += "＝住宅地より高めのことがある"
        head = "地価の目安（倍率地域のため路線価は無い）" if nta.get("area") == "bairitsu" else "路線価の目安"
        lines.append(
            f"• {head}：約{m2:g}万円/㎡（{near['year']}年 {near['kind']} {near['price_m2'] / 10000:g}万円/㎡ ×{lp.get('factor', 0.8):g}"
            f"。約{near['distance_m']:,}m 先の地点 {use}）{tail}"
            f"〔{PUBLIC_PRICE_CREDIT}。前面道路の路線価そのものではない〕"
        )
    if nta.get("area") == "rosenka":
        lines.append(
            f"• 路線価図：路線価地域（「{nta['town']}」は{year}の図 {nta['sheets']}枚に載る）。前面道路の数字は図で確認 {nta['index_url']}"
            f"〔{NTA_CREDIT}。図は画像のため数字は自動で読めない〕"
        )
    elif nta.get("area") == "bairitsu":
        url = f" {nta['ratio_url']}" if nta.get("ratio_url") else ""
        lines.append(
            f"• 路線価：倍率地域：固定資産税評価額×倍率（{nta['why']}・{year}）。倍率表{url}"
            f"〔{NTA_CREDIT}。索引と所在の書き方が違うだけの時は路線価地域のことがある〕"
        )
    return lines, est


def image_details(
    lp: dict[str, Any],
    land_m2: float | None,
    price_man: float | None,
    *,
    cfg: dict[str, Any] | None = None,
    getter: Callable[..., Any] | None = None,
    use_cache: bool = True,
    ocr: Any = None,
) -> dict[str, Any]:
    """路線価図・倍率表（画像の PDF）を文字読み取りで読む。Mac 以外・読めない時は理由だけ返す。値を作らない。"""
    import jarvis_property_gate_land_price_image as img

    c = merged_config(cfg)
    icfg = img.merged_config(c.get("image") if isinstance(c.get("image"), dict) else None)
    out: dict[str, Any] = {"lines": [], "tried": [], "est": {}, "ratio": None, "route": None}
    nta = lp.get("nta") or {}
    if not icfg.get("enabled", True) or nta.get("area") not in ("rosenka", "bairitsu"):
        return out
    def reader() -> Any:  # PDF が取れてから用意する（取れない時に道具を組み立てない）
        if ocr is not None:
            return ocr
        made, why = img.make_ocr(c["cache_dir"])
        if made is None:
            out["tried"].append(f"画像の読み取り：{why}")
        return made

    fx = Fetcher(getter, c["cache_dir"] if use_cache else None, int(c.get("cache_days") or 30))
    year = nta.get("year") or ""
    if nta["area"] == "bairitsu":
        pdf = fx.get(nta["ratio_pdf"]) if nta.get("ratio_pdf") else None
        if not pdf:
            out["tried"].append("倍率の読み取り：倍率表の PDF を取れなかった")
            return out
        rd = reader()
        if rd is None:
            return out
        rr = img.read_ratio(pdf, nta.get("rest") or nta.get("town") or "", ocr=rd, cfg=icfg)
        out["ratio"] = {k: rr.get(k) for k in ("ok", "town", "rows", "page", "why")}
        out["ratio"]["values"] = img.ratio_values(rr)
        line = img.ratio_line(rr, year, nta.get("ratio_pdf") or "")
        if line:
            out["lines"].append(line)
        else:
            out["tried"].append(f"倍率の読み取り：{rr.get('why') or '宅地の倍率が数字ではなかった'}")
        return out
    if "（丁目不明）" in str(nta.get("town")):
        out["tried"].append("路線価図の読み取り：丁目が分からず、どの図を読むか決められない")
        return out
    pdfs: list[tuple[str, bytes]] = []
    for sheet, url in nta.get("sheet_pdfs") or []:
        if len(pdfs) >= int(icfg["max_sheets"]):
            break
        body = fx.get(url)
        if body:
            pdfs.append((sheet, body))
    if not pdfs:
        out["tried"].append("路線価図の読み取り：図の PDF を取れなかった")
        return out
    rd = reader()
    if rd is None:
        return out
    names = {img._town_key(n) for n in nta.get("town_names") or []}
    rt = img.read_route_from_pdfs(pdfs, nta["town"], img.lot_of(_after_town(nta.get("rest") or "", nta["town"])), names, ocr=rd, cfg=icfg)
    if len(nta.get("sheet_pdfs") or []) > len(pdfs):
        rt["why"].append(f"図 {len(nta['sheet_pdfs'])}枚のうち {len(pdfs)}枚だけ読んだ")
    out["route"] = rt
    lines, est = img.route_lines(rt, nta["town"], year, nta.get("index_url") or "", land_m2, price_man)
    out["lines"] += lines
    out["est"] = est
    if not lines:
        out["tried"].append("路線価図の読み取り：" + "／".join(rt.get("why") or ["数字を出せなかった"]))
    return out


def _after_town(rest: str, town: str) -> str:
    """「直江町296-1」から町名を外して地番の部分だけにする（町名の中の数字を地番と読まないため）。"""
    for cand in (town, re.sub(r"町$", "", town)):
        if cand and rest.startswith(cand):
            return rest[len(cand):]
    return rest


def method_text(lp: dict[str, Any]) -> str:
    """判断ページの「路線価手法」の欄。"""
    nta = lp.get("nta") or {}
    head = {"rosenka": "路線価地域", "bairitsu": "倍率地域（固定資産税評価額×倍率）"}.get(nta.get("area") or "", "")
    if lp.get("est_m2_man"):
        tail = f"値は目安（最寄りの{lp['nearest']['kind']}×{lp.get('factor', 0.8):g}）"
        return f"{head}・{tail}" if head else tail
    return head

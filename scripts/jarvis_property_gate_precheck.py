#!/usr/bin/env python3
"""114 物件一次判定係 — Bカードを出す前の「最低限の調べ」（2026-12-13 松野さん依頼）。

Bカードが「未記載・未調査・材料不足」ばかりで判断できない、という指摘への直し。
実行時に AI は呼ばない（プログラムだけ）。追加の有料 API も使わない。対外送信はしない（下書きまで）。

工程（flow.md の P1〜P10 と同じ番号）:
  P1  種別        物件の紹介か、自分が送った問合せの受付控え等か（物件でなければ B に上げない）
  P2  元メール    取込済みの冒頭（snippet）＋ Gmail の全文から 所在・価格・利回り・構造・築年・面積・賃料 を読む
  P3  掲載URL     公開ページを1回読む（ログインが要るページは読まず、その旨を残す）
  P4  既存の調査  ホーク（Grok S1）／117 の結果を重ねる（「不明」は値にせず、試した記録として残す）
  P5  地点        所在が町名以上の時だけ、国土地理院の住所検索で座標にする
  P6  ハザード    重ねるハザードマップと同じ元データ（洪水の浸水深・土砂の警戒区域）を地点と周辺で読む
  P7  土地値      路線価（既存の調査にある時）× 土地面積。無ければ何が足りないかを残す
  P8  利回り      メール・掲載の表面利回り。賃料があれば 賃料×12÷価格。無ければ残す
  P9  やり取り    同じ相手の過去の物件メール（deals）・やり取り台帳（comm hub）・Gmail を探して1〜3行
  P10 まとめ      最低限（所在・価格・種別/構造・築年・利回りか賃料）が揃うか → 案（判断へ／紹介元へ聞く下書き）

  # 1件を調べ直してカードの中身を見る（Slack にも DB にも書かない）
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_precheck.py --deal-id UUID
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_precheck.py --deal-id UUID --card --out /path/card.md
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

JST = timezone(timedelta(hours=9))
CONFIG_PATH = REPO / "config" / "kurashift_re_inquiry_auto.yaml"
ASK_DRAFT_DIR = REPO / ".jarvis_state" / "property_gate_ask_drafts"

KIND_LISTING = "listing"
KIND_LABEL = {
    "own_form_receipt": "自分が送った問合せフォームの受付控え",
    "own_handoff_copy": "自分たちが送った問合せ依頼メールの控え",
    "no_listing_reply": "「紹介できる物件はない」という返信",
}

# 最低限の材料（どれかが無ければ「材料不足」）。config の b_precheck.required で変えられる
DEFAULT_REQUIRED = ("location_town", "price", "kind_or_structure", "built", "yield_or_rent")
REQUIRED_LABEL = {
    "location_town": "所在（町名まで）",
    "price": "価格",
    "kind_or_structure": "種別・構造",
    "built": "築年",
    "yield_or_rent": "利回りまたは賃料",
    "area": "土地・建物の面積",
}
# 紹介元へ聞く項目（材料不足の時の下書きに並べる）
ASK_ITEMS = {
    "location_town": "所在地（地番または住居表示まで）",
    "price": "販売価格",
    "kind_or_structure": "種別・構造・階数・戸数",
    "built": "築年月",
    "yield_or_rent": "現況の賃料（レントロール）と満室時の想定賃料",
    "building_area": "建物面積（延床）",
    "land_area": "土地面積（公簿）と接道",
    "route_price": "固定資産税評価額または路線価の分かる資料",
    "layout": "間取り・現況（入居中／空室）",
}

UNKNOWN_WORDS = ("", "不明", "未記載", "要確認", "—", "-", "なし", "None", "null")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def nfkc(text: Any) -> str:
    return unicodedata.normalize("NFKC", str(text or ""))


def load_config() -> dict[str, Any]:
    """config/kurashift_re_inquiry_auto.yaml の b_precheck。読めなければ既定（調べは行う・B には上げる）。"""
    cfg: dict[str, Any] = {}
    try:
        import yaml

        cfg = (yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}).get("b_precheck") or {}
    except Exception:
        cfg = {}
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "required": list(cfg.get("required") or DEFAULT_REQUIRED),
        "hold_when_insufficient": bool(cfg.get("hold_when_insufficient", False)),
        "non_listing_to_c": bool(cfg.get("non_listing_to_c", True)),
        "hazard_radius_m": int(cfg.get("hazard_radius_m", 250)),
    }


def sj_of(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json")
    return sj if isinstance(sj, dict) else {}


def grok_of(deal: dict[str, Any]) -> dict[str, Any]:
    g = sj_of(deal).get("grok")
    return g if isinstance(g, dict) else {}


# --- P1 種別 ---------------------------------------------------------------

def mail_kind(deal: dict[str, Any], text: str | None = None) -> str:
    """listing か、物件ではない型の名前。取込済みの題名と冒頭だけで見る（通信しない）。"""
    from jarvis_kurashift_mail_not_listing import is_own_form_receipt, not_listing_reason

    sj = sj_of(deal)
    title = str(deal.get("title") or "")
    body = text if text is not None else str(sj.get("snippet") or "")
    intro = bool(sj.get("kamiooya_intro"))
    if grok_of(deal):  # ホークの調査がある行は物件として扱う
        return KIND_LISTING
    r = not_listing_reason(title, body, is_intro=intro)
    if r:
        return r
    if not intro and is_own_form_receipt(title, body):
        return "own_form_receipt"
    return KIND_LISTING


# --- P2 元メールから読む ---------------------------------------------------

_LABEL_HEAD = r"^[\s●■◆◇・＊*\-－―▼▶◎○【\[（(]*"
_LABEL_TAIL = r"[\s】\]）)]*[:：＝=\s]\s*(.+?)\s*$"
_LABELS: dict[str, str] = {
    "location": r"(?:物件)?所在地?|住所",
    "price": r"(?:販売|売買|物件|売出|希望)?価格",
    "yield": r"(?:表面|想定|満室時?|現況)?利回り",
    "structure": r"構造(?:・階数|/階数)?|建物構造",
    "kind": r"(?:物件)?種別|(?:物件)?種目",
    "built": r"築年月?|建築年月?|竣工(?:年月)?|完成(?:年月)?",
    "land_area": r"土地面積|敷地面積|地積",
    "building_area": r"建物面積|延床面積|延べ床面積|専有面積",
    "layout": r"間取り?",
    "station": r"交通|最寄り?駅|沿線(?:・駅)?|アクセス",
    "rent_annual": r"(?:満室時?|想定|現況)?(?:年間)?(?:賃料|収入|家賃)(?:収入)?(?:\(年\)|（年）)?|満室時?年収|想定年収|現況年収|年収",
    "rent_monthly": r"月額賃料|月額家賃|賃料\(月\)|家賃\(月\)|月収",
}
_KIND_WORDS = (
    ("戸建", r"戸建|一戸建|一軒家"),
    ("一棟アパート", r"一棟アパート|1棟アパート|アパート"),
    ("一棟マンション", r"一棟マンション|1棟マンション|一棟ビル|ビル"),
    ("区分", r"区分マンション|区分"),
    ("土地", r"売土地|売地"),
)
_STRUCT_WORDS = r"(木造|軽量鉄骨造?|重量鉄骨造?|鉄骨鉄筋コンクリート造?|鉄筋コンクリート造?|鉄骨造|SRC造?|RC造?|S造)"


def _label_value(text: str, pattern: str) -> str:
    rx = re.compile(_LABEL_HEAD + r"(?:" + pattern + r")" + _LABEL_TAIL, re.MULTILINE)
    for m in rx.finditer(text):
        v = m.group(1).strip(" 　:：")
        if v and v not in UNKNOWN_WORDS:
            return v[:120]
    return ""


def price_to_man(raw: str) -> float | None:
    """「130,000,000円」「1億3,000万円」「500万」→ 万円。"""
    t = nfkc(raw).replace(" ", "")
    m = re.search(r"(\d+(?:\.\d+)?)億(?:(\d[\d,]*)万)?", t)
    if m:
        return float(m.group(1)) * 10000 + (float(m.group(2).replace(",", "")) if m.group(2) else 0.0)
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)万", t)
    if m:
        return float(m.group(1).replace(",", ""))
    m = re.search(r"(\d[\d,]{4,})円", t)
    if m:
        return float(m.group(1).replace(",", "")) / 10000.0
    return None


def pct_of(raw: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", nfkc(raw))
    return float(m.group(1)) if m else None


def built_year(raw: str) -> int | None:
    t = nfkc(raw)
    m = re.search(r"(19[0-9]{2}|20[0-4][0-9])\s*年?", t)
    if m:
        return int(m.group(1))
    eras = {"昭和": 1925, "平成": 1988, "令和": 2018, "S": 1925, "H": 1988, "R": 2018}
    m = re.search(r"(昭和|平成|令和|S|H|R)\s*(\d{1,2}|元)\s*年?", t)
    if m:
        n = 1 if m.group(2) == "元" else int(m.group(2))
        return eras[m.group(1)] + n
    return None


def area_m2(raw: str) -> float | None:
    t = nfkc(raw)
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(?:㎡|m2|m²|平米|平方メートル)", t)
    if m:
        return float(m.group(1).replace(",", ""))
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*坪", t)
    if m:
        return float(m.group(1).replace(",", "")) * 3.30578
    return None


def parse_listing_facts(text: str) -> dict[str, str]:
    """「●所在地：…」のような見出し付きの行から材料を読む（見出しが無い物は読まない）。"""
    t = nfkc(text).replace("\r", "")
    out: dict[str, str] = {}
    for key, pat in _LABELS.items():
        v = _label_value(t, pat)
        if v:
            out[key] = v
    if "structure" not in out:
        m = re.search(_STRUCT_WORDS, t)
        if m:
            out["structure"] = m.group(1)
    if "kind" not in out:
        head = t[:700]  # 署名・広告の言葉を拾わないよう、題名と冒頭だけで推定する
        for name, pat in _KIND_WORDS:
            if re.search(pat, head):
                out["kind"] = f"{name}（本文の言葉から推定）"
                break
        else:
            if re.search(r"レントロール|満室|稼働|総戸数|全\d+戸|一棟|1棟", head):
                out["kind"] = "一棟もの（推定：満室・稼働・レントロールの記載から）"
    # 値の形が合わない物は捨てる（見出しだけ当たって別の文を拾うのを防ぐ）
    if "price" in out and price_to_man(out["price"]) is None:
        out.pop("price")
    if "yield" in out and pct_of(out["yield"]) is None:
        out.pop("yield")
    if "built" in out and built_year(out["built"]) is None:
        out.pop("built")
    for k in ("land_area", "building_area"):
        if k in out and area_m2(out[k]) is None:
            out.pop(k)
    for k in ("rent_annual", "rent_monthly"):
        if k in out and price_to_man(out[k]) is None:
            out.pop(k)
    return out


def fetch_mail_text(deal: dict[str, Any]) -> tuple[str, str]:
    """(本文, 取れなかった理由)。Mac の Gmail 接続がある時だけ全文を読む。"""
    sj = sj_of(deal)
    gid = str(sj.get("gmail_id") or "").strip()
    if not gid:
        return "", "元メールの番号（gmail_id）が無い"
    try:
        import jarvis_kurashift_property_mail_match as mm

        source = str(deal.get("source") or sj.get("account") or "mail_admin")
        token = mm.TOKEN_BY_SOURCE.get(source) or mm.TOKEN_BY_SOURCE.get(str(sj.get("account") or ""))
        if not token:
            return "", f"この取込元（{source}）の Gmail 接続が無い"
        svc = mm.gmail_service(token)
        msg = svc.users().messages().get(userId="me", id=gid, format="full").execute()
        body = mm.decode_body(msg.get("payload") or {})
        return (body, "") if body.strip() else ("", "Gmail の本文が空（HTML だけのメール）")
    except Exception as e:  # Gmail に届かない環境（GHA 等）でも止めない
        return "", f"Gmail の全文を読めなかった（{type(e).__name__}）"


# --- P3 掲載URL ------------------------------------------------------------

def listing_url_of(deal: dict[str, Any]) -> str:
    sj, g = sj_of(deal), grok_of(deal)
    for src in (g, sj):
        for k in ("url", "listing_url", "inquiry_url"):
            v = str(src.get(k) or "").strip()
            if v.startswith("http"):
                return v.split("（")[0].split(" ")[0]
    m = re.search(r"https?://[^\s\"'<>）)」]+", str(sj.get("snippet") or ""))
    return m.group(0).rstrip(".,、。") if m else ""


def _html_to_text(html: str) -> str:
    t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|dd|dt|th|td|h[1-6])>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"&nbsp;|&#160;", " ", t)
    return re.sub(r"[ \t　]+", " ", t)


def fetch_listing_page(url: str, *, getter: Callable[..., Any] | None = None) -> tuple[str, str]:
    """(公開ページの文字, 読めなかった理由)。ログインはしない。1回だけ読む。"""
    if not url:
        return "", "掲載URLが無い"
    try:
        if getter is None:
            import requests

            getter = requests.get
        r = getter(url, timeout=12, headers={"User-Agent": "Mozilla/5.0 (property-precheck)"}, allow_redirects=True)
    except Exception as e:
        return "", f"掲載ページを開けなかった（{type(e).__name__}）"
    status = int(getattr(r, "status_code", 0) or 0)
    final = str(getattr(r, "url", "") or "")
    html = str(getattr(r, "text", "") or "")
    if status in (401, 403):
        return "", f"掲載ページは会員ログインが必要（{status}）。ログインはしない決まり"
    if status >= 400 or not html:
        return "", f"掲載ページを読めなかった（HTTP {status}）"
    text = _html_to_text(html)
    looks_login = bool(re.search(r"login|signin|sign_in|auth", final, re.I)) or (
        'type="password"' in html.lower() and not parse_listing_facts(text).get("price")
    )
    if looks_login:
        return "", "掲載ページは会員ログインが必要。ログインはしない決まり"
    return text[:20000], ""


# --- P5 地点 / P6 ハザード -------------------------------------------------

def town_level(location: str) -> bool:
    """所在が町名以上（市区町村より細かい）か。"""
    t = nfkc(location).replace(" ", "")
    if not re.search(r"[市区町村郡]", t):  # 「岡崎」のような地名だけは市までと同じ扱い
        return False
    t = re.sub(r"^.{2,3}?[都道府県]", "", t, count=1)
    t = re.sub(r"^.+?郡.+?[町村]", "", t, count=1)
    t = re.sub(r"^.+?市", "", t, count=1)
    t = re.sub(r"^[^\d]{1,5}区", "", t, count=1)
    t = re.sub(r"^(内|付近|周辺|エリア|某所)+", "", t)
    return len(t) >= 2


def geocode(location: str, *, getter: Callable[..., Any] | None = None) -> tuple[tuple[float, float] | None, str]:
    """国土地理院の住所検索（無料・鍵なし）。((緯度, 経度), 理由)。"""
    try:
        if getter is None:
            import requests

            getter = requests.get
        r = getter(
            "https://msearch.gsi.go.jp/address-search/AddressSearch",
            params={"q": nfkc(location)},
            timeout=12,
        )
        rows = r.json() if getattr(r, "status_code", 200) == 200 else []
    except Exception as e:
        return None, f"住所検索に届かなかった（{type(e).__name__}）"
    if not rows:
        return None, "住所検索で地点が見つからなかった"
    lon, lat = rows[0]["geometry"]["coordinates"][:2]
    return (float(lat), float(lon)), ""


HAZARD_TILE = "https://disaportaldata.gsi.go.jp/raster/{layer}/{z}/{x}/{y}.png"
FLOOD_LAYER = "01_flood_l2_shinsuishin_data"
SLIDE_LAYERS = (
    ("土石流", "05_dosekiryukeikaikuiki"),
    ("急傾斜地", "05_kyukeishakeikaikuiki"),
    ("地すべり", "05_jisuberikeikaikuiki"),
)
# 浸水深の凡例の色（重ねるハザードマップ・想定最大規模）→ (帯, 下限m)
FLOOD_BANDS = (
    ((247, 245, 169), "0.5m未満", 0.0),
    ((255, 216, 192), "0.5〜3m", 0.5),
    ((255, 183, 183), "3〜5m", 3.0),
    ((255, 145, 145), "5〜10m", 5.0),
    ((242, 133, 201), "10〜20m", 10.0),
    ((220, 122, 220), "20m以上", 20.0),
)


def tile_xy(lat: float, lon: float, z: int) -> tuple[int, int, int, int]:
    n = 2**z
    xf = (lon + 180.0) / 360.0 * n
    lat_r = math.radians(lat)
    yf = (1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n
    x, y = int(xf), int(yf)
    return x, y, min(255, int((xf - x) * 256)), min(255, int((yf - y) * 256))


def flood_band(rgb: tuple[int, int, int]) -> tuple[str, float]:
    best = min(FLOOD_BANDS, key=lambda b: sum((a - c) ** 2 for a, c in zip(b[0], rgb)))
    return best[1], best[2]


class TileReader:
    """ハザードの画像タイルを点で読む（同じタイルは1回だけ取る）。404 は「色なし＝該当なし」。"""

    def __init__(self, getter: Callable[..., Any] | None = None, z: int = 16) -> None:
        self.getter = getter
        self.z = z
        self.cache: dict[tuple[str, int, int], Any] = {}
        self.errors = 0

    def _tile(self, layer: str, x: int, y: int) -> Any:
        key = (layer, x, y)
        if key in self.cache:
            return self.cache[key]
        img = None
        try:
            if self.getter is None:
                import requests

                self.getter = requests.get
            r = self.getter(HAZARD_TILE.format(layer=layer, z=self.z, x=x, y=y), timeout=12)
            if r.status_code == 200:
                import io

                from PIL import Image

                img = Image.open(io.BytesIO(r.content)).convert("RGBA")
            elif r.status_code != 404:
                self.errors += 1
        except Exception:
            self.errors += 1
        self.cache[key] = img
        return img

    def pixel(self, layer: str, lat: float, lon: float) -> tuple[int, int, int] | None:
        x, y, px, py = tile_xy(lat, lon, self.z)
        img = self._tile(layer, x, y)
        if img is None:
            return None
        r, g, b, a = img.getpixel((px, py))
        return (r, g, b) if a > 0 else None


def _ring(lat: float, lon: float, radius_m: int) -> list[tuple[float, float]]:
    """地点と、その周りの点（半径の半分と全部・8方向）。"""
    pts = [(lat, lon)]
    for rad in (radius_m / 2.0, float(radius_m)):
        for i in range(8):
            ang = math.pi / 4 * i
            dlat = rad * math.cos(ang) / 111320.0
            dlon = rad * math.sin(ang) / (111320.0 * math.cos(math.radians(lat)))
            pts.append((lat + dlat, lon + dlon))
    return pts


def hazard_at(lat: float, lon: float, *, radius_m: int = 250, reader: TileReader | None = None) -> dict[str, Any]:
    """洪水（想定最大規模の浸水深）と土砂（警戒区域）を、地点と周辺で読む。"""
    rd = reader or TileReader()
    pts = _ring(lat, lon, radius_m)
    here = rd.pixel(FLOOD_LAYER, lat, lon)
    flood_here = flood_band(here) if here else None
    around = [flood_band(c) for c in (rd.pixel(FLOOD_LAYER, a, b) for a, b in pts[1:]) if c]
    flood_max = max([x for x in ([flood_here] if flood_here else []) + around], key=lambda b: b[1], default=None)
    slides_here: list[str] = []
    slides_near: list[str] = []
    for name, layer in SLIDE_LAYERS:
        if rd.pixel(layer, lat, lon):
            slides_here.append(name)
        elif any(rd.pixel(layer, a, b) for a, b in pts[1:]):
            slides_near.append(name)
    return {
        "ok": rd.errors == 0,
        "errors": rd.errors,
        "flood_here": flood_here[0] if flood_here else "色なし（想定なし）",
        "flood_here_floor_m": flood_here[1] if flood_here else None,
        "flood_around_max": flood_max[0] if flood_max else "色なし（想定なし）",
        "flood_around_floor_m": flood_max[1] if flood_max else None,
        "slide_here": slides_here,
        "slide_near": slides_near,
        "radius_m": radius_m,
        "lat": round(lat, 6),
        "lon": round(lon, 6),
    }


# --- P4 既存の調査 ---------------------------------------------------------

def _known(v: Any) -> str:
    s = str(v if v is not None else "").strip()
    return "" if s in UNKNOWN_WORDS else s


def prior_research(deal: dict[str, Any]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """(使える値, 先の調査で「取れなかった」と書かれた理由の一覧)。"""
    sj, g = sj_of(deal), grok_of(deal)
    facts: dict[str, dict[str, str]] = {}
    tried: list[str] = []

    def put(key: str, value: Any, source: str) -> None:
        s = _known(value)
        if s and key not in facts:
            facts[key] = {"value": s, "source": source}

    for key, names in (
        ("location", ("location",)),
        ("land_area", ("land_area",)),
        ("building", ("building",)),
        ("route_price_tsubo", ("route_price_tsubo",)),
        ("land_appraisal_man", ("land_appraisal_man",)),
        ("land_ratio", ("land100_ratio", "land_ratio")),
        ("hazard_eval", ("hazard_eval",)),
        ("hazard_flood", ("hazard_flood",)),
        ("hazard_landslide", ("hazard_landslide",)),
        ("yield", ("surface_yield_pct", "gross_yield_pct", "yield_pct")),
    ):
        for n in names:
            put(key, g.get(n), "ホーク（Grok S1）の調査")
            put(key, sj.get(n), "ホーク（Grok S1）の調査")
    r117 = sj.get("research_117") if isinstance(sj.get("research_117"), dict) else {}
    fields = r117.get("fields") if isinstance(r117.get("fields"), dict) else {}
    reasons: dict[str, int] = {}
    for name, f in fields.items():
        if not isinstance(f, dict):
            continue
        v = _known(f.get("value"))
        key = {"yield_pct": "yield", "land_value_man": "land_appraisal_man", "land_ratio_pct": "land_ratio"}.get(
            name, name
        )
        if v:
            put(key, v, "117 の調査")
        else:
            b = str(f.get("basis") or "").strip()
            if b:
                reasons[b] = reasons.get(b, 0) + 1
    for b, n in sorted(reasons.items(), key=lambda x: -x[1])[:2]:
        tried.append(f"117 の調査（{n}項目）：{b[:110]}")
    return facts, tried


# --- P9 やり取り -----------------------------------------------------------

FREE_MAIL = ("gmail.com", "yahoo.co.jp", "icloud.com", "outlook.com", "outlook.jp", "hotmail.com", "docomo.ne.jp",
             "ezweb.ne.jp", "softbank.ne.jp", "nifty.com")


def sender_of(deal: dict[str, Any]) -> dict[str, str]:
    raw = str(sj_of(deal).get("from") or "")
    m = re.search(r"<([^>]+)>", raw)
    addr = (m.group(1) if m else raw).strip().lower()
    name = re.sub(r"<[^>]*>", "", raw).strip().strip('"').strip()
    domain = addr.split("@")[-1] if "@" in addr else ""
    key = addr if domain in FREE_MAIL else domain
    return {"addr": addr if "@" in addr else "", "name": name, "domain": domain, "key": key}


def _day(iso: Any) -> str:
    s = str(iso or "")
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(JST).strftime("%m/%d")
    except Exception:
        return s[:10]


def history_lines(deal: dict[str, Any], sb: Any = None, *, gmail: bool = True) -> tuple[list[str], list[str]]:
    """(要点の行 1〜3、探した場所と取れなかった理由)。"""
    who = sender_of(deal)
    lines: list[str] = []
    tried: list[str] = []
    if not who["key"]:
        return [], ["やり取り：差出人が分からず探せなかった"]
    label = who["name"] or who["key"]
    # 1) 同じ相手から取込済みの物件メール（KURASHIFT deals）
    if sb is None:
        tried.append("取込済みの物件メール：DB に届かず未確認")
    else:
        try:
            res = (
                sb.table("kurashift_re_deals")
                .select("id,title,status,inquiry_status,first_seen_at")
                .ilike("summary_json->>from", f"%{who['key']}%")
                .order("first_seen_at", desc=True)
                .limit(50)
                .execute()
            )
            rows = [r for r in (res.data or []) if str(r.get("id")) != str(deal.get("id"))]
            if rows:
                asked = sum(1 for r in rows if str(r.get("inquiry_status") or "none") not in ("", "none"))
                passed = sum(1 for r in rows if str(r.get("status") or "") in ("pass", "passed", "skip"))
                lines.append(
                    f"• 同じ相手（{label}）からの物件メール：他に{len(rows)}件"
                    f"（問合せ済み {asked}件・見送り {passed}件。直近 {_day(rows[0].get('first_seen_at'))}"
                    f"「{str(rows[0].get('title') or '')[:24]}」）"
                )
            else:
                lines.append(f"• 同じ相手（{label}）からの物件メール：この1件だけ（初めての相手）")
        except Exception as e:
            tried.append(f"取込済みの物件メール：読めなかった（{type(e).__name__}）")
    # 3) Gmail（Mac の接続がある時だけ・件数と直近）
    if gmail:
        try:
            import jarvis_kurashift_property_mail_match as mm

            total = 0
            sent = 0
            latest = ""
            connected = 0
            for token in sorted(set(mm.TOKEN_BY_SOURCE.values())):
                try:
                    svc = mm.gmail_service(token)
                except Exception:
                    continue
                connected += 1
                for q, is_sent in ((f"from:{who['key']} newer_than:2y", False), (f"to:{who['key']} newer_than:2y", True)):
                    res = svc.users().messages().list(userId="me", q=q, maxResults=30).execute()
                    ids = res.get("messages") or []
                    total += len(ids)
                    sent += len(ids) if is_sent else 0
                    if ids and not is_sent and not latest:
                        m = svc.users().messages().get(
                            userId="me", id=ids[0]["id"], format="metadata", metadataHeaders=["Subject", "Date"]
                        ).execute()
                        hm = {h["name"].lower(): h["value"] for h in (m.get("payload") or {}).get("headers") or []}
                        latest = f"{str(hm.get('date') or '')[5:16].strip()}「{str(hm.get('subject') or '')[:24]}」"
            if not connected:
                tried.append("Gmail：この環境に接続が無く未確認")
            elif total:
                lines.append(
                    f"• Gmail（2年分）：この相手と{total}通（うち自分から {sent}通）"
                    + (f"。直近の受信 {latest}" if latest else "")
                )
            else:
                tried.append("Gmail（2年分）：この相手とのメールは見つからず")
        except Exception as e:
            tried.append(f"Gmail：読めなかった（{type(e).__name__}）")
    if sb is not None:
        # 2) やり取り台帳（Gmail・Chatwork・LINE をまとめた comm hub）
        try:
            q = who["name"] or who["domain"]
            q = re.sub(r"(株式会社|有限会社|合同会社|\(株\)|㈱|\(有\))", " ", q).strip().split(" ")[0]
            if len(q) >= 2:
                res = sb.rpc("comm_search", {"p_query": q, "p_limit": 5}).execute()
                rows = res.data or []
                if rows:
                    r0 = rows[0]
                    lines.append(
                        f"• やり取り台帳（メール・Chatwork・LINE）：「{q}」で{len(rows)}件"
                        f"（直近 {_day(r0.get('occurred_at'))} {r0.get('channel')}"
                        f"「{str(r0.get('subject') or '')[:24]}」）"
                    )
                else:
                    tried.append(f"やり取り台帳（メール・Chatwork・LINE）：「{q}」で0件")
        except Exception as e:
            tried.append(f"やり取り台帳：読めなかった（{type(e).__name__}）")
    tried.append("神大家DB（Q&A の過去記録）：114 から引く口がまだ無く未確認")
    return lines[:3], tried


# --- P7 / P8 / P10 まとめ --------------------------------------------------

def _fmt_man(v: float) -> str:
    return f"{v:,.0f}万円" if v < 10000 else f"{v / 10000:g}億円（{v:,.0f}万円）"


def seismic_note(year: int | None) -> str:
    if year is None:
        return ""
    age = datetime.now(JST).year - year
    kind = "新耐震" if year >= 1982 else ("旧耐震の可能性（1981年6月より前の確認なら旧耐震）" if year >= 1981 else "旧耐震")
    return f"築約{age}年・{kind}"


def run_precheck(
    deal: dict[str, Any],
    sb: Any = None,
    *,
    online: bool = True,
    cfg: dict[str, Any] | None = None,
    mail_text: str | None = None,
    getter: Callable[..., Any] | None = None,
    reader: TileReader | None = None,
) -> dict[str, Any]:
    """最低限の調べ P1〜P10。通信に失敗しても止めず、試した記録として残す。"""
    cfg = cfg or load_config()
    sj = sj_of(deal)
    out: dict[str, Any] = {
        "at": now_iso(),
        "kind": KIND_LISTING,
        "facts": {},
        "tried": [],
        "history": [],
        "missing": [],
        "ask_items": [],
        "sufficient": False,
        "proposal": "",
        "ask_draft": "",
    }
    facts: dict[str, dict[str, str]] = out["facts"]
    tried: list[str] = out["tried"]

    def put(key: str, value: Any, source: str) -> None:
        s = _known(value)
        if s and key not in facts:
            facts[key] = {"value": s, "source": source}

    # P1 種別
    snippet = str(sj.get("snippet") or "")
    out["kind"] = mail_kind(deal)
    # P9 は物件でない時も要る（「いつ・誰に聞いたか」が判断材料になる）
    h_lines, h_tried = history_lines(deal, sb, gmail=online)
    out["history"] = h_lines
    if out["kind"] != KIND_LISTING:
        tried += h_tried
        label = KIND_LABEL.get(out["kind"], out["kind"])
        m = re.search(r"お問い?合わ?せ内容\s*[\]】:：]?\s*\n?\s*([^\r\n]{4,80})", snippet)
        if m:
            out["history"] = [
                f"• {_day(deal.get('first_seen_at'))} に自分が送った内容：「{m.group(1).strip()}」"
            ] + out["history"][:2]
        out["proposal"] = (
            f"物件の紹介ではありません（{label}）。問合せ送信の判断は不要です。"
            "相手からの物件の紹介が届いたら、その時にあらためて判定します。"
        )
        out["missing"] = ["物件そのもの"]
        return out

    # P2 元メール（全文 → 無ければ取込済みの冒頭）
    body = mail_text
    if body is None and online:
        body, why = fetch_mail_text(deal)
        if why:
            tried.append(f"元メールの全文：{why}。取込済みの冒頭500字だけで読んだ")
    mail_facts = parse_listing_facts(f"{deal.get('title') or ''}\n{body or snippet}")
    for k, v in mail_facts.items():
        put(k, v, "元メールの本文")

    # P3 掲載URL（公開ページ）
    url = listing_url_of(deal)
    out["listing_url"] = url
    if url and online:
        page, why = fetch_listing_page(url, getter=getter)
        if why:
            tried.append(f"掲載ページ：{why}")
        else:
            got = parse_listing_facts(page)
            for k, v in got.items():
                put(k, v, "掲載ページ（公開）")
            if not got:
                tried.append("掲載ページ：開けたが、見出し付きの物件項目（価格・所在など）は読めなかった")
    elif not url:
        tried.append("掲載ページ：メールに掲載URLが無い")

    # P4 既存の調査（ホーク・117）
    prior, prior_tried = prior_research(deal)
    for k, f in prior.items():
        put(k, f["value"], f["source"])
    tried += prior_tried

    # 取込時の列（メール本文から取込が拾った値）
    if deal.get("price_man") not in (None, ""):
        put("price", f"{float(deal['price_man']):g}万円", "取込時の読取り")
    if deal.get("yield_pct") not in (None, ""):
        y = float(deal["yield_pct"])
        put("yield", f"{y * 100 if y < 1.5 else y:g}%", "取込時の読取り")
    if deal.get("structure"):
        put("kind", deal.get("structure"), "取込時の読取り")
    loc = facts.get("location", {}).get("value") or ""
    if not loc and deal.get("area"):
        put("location", deal.get("area"), "取込時の読取り（市名だけ）")
        loc = str(deal.get("area"))

    price = price_to_man(facts["price"]["value"]) if "price" in facts else None
    year = built_year(facts["built"]["value"]) if "built" in facts else None
    land = area_m2(facts["land_area"]["value"]) if "land_area" in facts else None
    precise = bool(loc) and town_level(loc)

    # P5 地点 / P6 ハザード
    if facts.get("hazard_eval") or facts.get("hazard_flood"):
        pass  # 先の調査にハザードがある（カードの元の節に出る）
    elif not loc:
        tried.append("ハザード：所在が分からず、地点を決められない")
    elif not precise:
        tried.append(f"ハザード：所在が「{loc}」までで、地点を決められない（町名・番地が要る）")
    elif online:
        pt, why = geocode(loc, getter=getter)
        if not pt:
            tried.append(f"ハザード：{why}（「{loc}」）")
        else:
            hz = hazard_at(pt[0], pt[1], radius_m=int(cfg.get("hazard_radius_m", 250)), reader=reader)
            out["hazard"] = hz
            if not hz["ok"]:
                tried.append("ハザード：一部の地図データを読めなかった（重ねるハザードマップで要確認）")
    else:
        tried.append("ハザード：通信なしの実行のため未確認")

    # P7 土地値（路線価×面積）
    rp_raw = facts.get("route_price_tsubo", {}).get("value") or ""
    if facts.get("land_appraisal_man") or facts.get("land_ratio"):
        pass
    elif rp_raw and land:
        m = re.search(r"\d[\d,]*(?:\.\d+)?", nfkc(rp_raw))
        if m and price:
            val = float(m.group(0).replace(",", "")) * land / 3.30578
            out["land_value"] = {
                "value_man": round(val),
                "ratio_pct": round(val / price * 100),
                "basis": f"路線価 {rp_raw}万円/坪 × 土地 {land:g}㎡",
            }
    else:
        need = [n for n, ok in (("土地面積", land), ("路線価", rp_raw), ("番地までの所在", precise)) if not ok]
        tried.append(
            "土地値（路線価×面積）：" + "・".join(need) + "が無く計算できない"
            "（路線価は全国地価マップの画面で引く物で、114 が自動で引ける道具はまだ無い）"
        )

    # P8 利回り
    if "yield" not in facts:
        ann = price_to_man(facts["rent_annual"]["value"]) if "rent_annual" in facts else None
        mon = price_to_man(facts["rent_monthly"]["value"]) if "rent_monthly" in facts else None
        if ann is None and mon is not None:
            ann = mon * 12
        if ann and price:
            out["yield_calc"] = {
                "pct": round(ann / price * 100, 2),
                "basis": f"年間賃料 {ann:g}万円 ÷ 価格 {price:g}万円",
            }
        else:
            tried.append(
                "利回り：メール・掲載に利回りも賃料も無い。近隣の賃料相場を自動で引ける道具はまだ無く、想定利回りは出していない"
            )

    # P9 やり取り（上で取得済み）
    tried += h_tried

    # P10 最低限が揃うか
    have = {
        "location_town": precise,
        "price": price is not None,
        "kind_or_structure": bool(facts.get("kind") or facts.get("structure") or facts.get("building")),
        "built": year is not None or bool(facts.get("building")),
        "yield_or_rent": bool(facts.get("yield") or out.get("yield_calc")),
        "area": bool(land or facts.get("building_area") or facts.get("building")),
    }
    out["have"] = have
    missing_keys = [k for k in cfg.get("required") or DEFAULT_REQUIRED if not have.get(k, False)]
    out["missing"] = [REQUIRED_LABEL.get(k, k) for k in missing_keys]
    out["sufficient"] = not missing_keys
    ask = [k for k in missing_keys if k != "area"]
    if not land:
        ask.append("land_area")
    if not (facts.get("building_area") or facts.get("building")):
        ask.append("building_area")
    if not (rp_raw or facts.get("land_appraisal_man") or facts.get("land_ratio")):
        ask.append("route_price")
    if not facts.get("layout") and not facts.get("building"):
        ask.append("layout")
    seen: set[str] = set()
    out["ask_items"] = [ASK_ITEMS[k] for k in ask if k in ASK_ITEMS and not (k in seen or seen.add(k))]
    out["year"] = year
    out["price_man"] = price
    out["sieve_view"] = sieve_view(deal, out)
    if out["sufficient"]:
        out["proposal"] = "最低限の材料は揃っています。下の「ふるい線で見ると」を目安に Yes／No を決めてください。"
    else:
        fails = [x.split("＝")[0] for x in out["sieve_view"][1:] if "＝外れ" in x]
        out["proposal"] = (
            "材料不足（無い物：" + "・".join(out["missing"]) + "）。"
            "案：問合せの前に、紹介元へ足りない項目を聞く（下書きあり・未送信）。"
            + (
                f"ただし今ある材料だけでも、ふるい線の外れが{len(fails)}つ（" + "・".join(fails) + "）あります。"
                "見送り寄りなら、聞かずに No でかまいません。"
                if fails
                else "条件から遠ければ No で見送り。"
            )
        )
        out["ask_draft"] = ask_draft_text(deal, out)
    return out


def view_deal(deal: dict[str, Any], pre: dict[str, Any]) -> dict[str, Any]:
    """カード表示用の写し。空の欄だけ、調べで取れた値で埋める（DB の行・ふるいの判定は変えない）。"""
    d = copy.deepcopy(deal)
    sj = d.get("summary_json") if isinstance(d.get("summary_json"), dict) else {}
    d["summary_json"] = sj
    facts = pre.get("facts") or {}

    def val(k: str) -> str:
        return str((facts.get(k) or {}).get("value") or "")

    if d.get("price_man") in (None, "") and pre.get("price_man") is not None:
        d["price_man"] = pre["price_man"]
    if d.get("yield_pct") in (None, ""):
        y = pct_of(val("yield")) if val("yield") else (pre.get("yield_calc") or {}).get("pct")
        if y is not None:
            d["yield_pct"] = y
    g = sj.get("grok") if isinstance(sj.get("grok"), dict) else {}
    for key, fk in (("location", "location"), ("land_area", "land_area")):
        if not (g.get(key) or sj.get(key)) and val(fk):
            sj[key] = val(fk)
    if not (g.get("building") or sj.get("building")):
        parts = [val("kind"), val("structure"), val("built"), val("building_area"), val("layout")]
        b = " · ".join(p for p in parts if p)
        if b:
            sj["building"] = b
    if not d.get("structure") and (val("kind") or val("structure")):
        d["structure"] = val("kind") or val("structure")
    lv = pre.get("land_value") or {}
    if lv and not (g.get("land_appraisal_man") or sj.get("land_appraisal_man")):
        sj["land_appraisal_man"] = str(lv.get("value_man"))
    hz = pre.get("hazard") or {}
    if hz and not (g.get("hazard_flood") or sj.get("hazard_flood")):
        sj["hazard_flood"] = f"{hz.get('flood_here')}（周辺{hz.get('radius_m')}m内の最大 {hz.get('flood_around_max')}）"
        slide = hz.get("slide_here") or []
        near = hz.get("slide_near") or []
        sj["hazard_landslide"] = (
            ("警戒区域に該当（" + "・".join(slide) + "）") if slide
            else (("地点は外。周辺に" + "・".join(near) + "の警戒区域あり") if near else "警戒区域の色なし")
        )
    return d


def sieve_view(deal: dict[str, Any], pre: dict[str, Any]) -> list[str]:
    """取れた材料でふるい線を当てた時の見え方（表示だけ。振分は変えない）。"""
    try:
        from jarvis_inquiry_sieve import evaluate_sieve

        sv = evaluate_sieve(view_deal(deal, pre))
    except Exception:
        return []
    mark = {"pass": "合う", "fail": "外れ", "unknown": "不明"}
    out = []
    for c in sv.get("checks") or []:
        r = str(c.get("result"))
        if r == "pass":
            continue
        out.append(f"{c.get('label')}＝{mark.get(r, r)}" + (f"（{c.get('detail')}）" if c.get("detail") else ""))
    head = "1棟もの。" if sv.get("kind") == "building" else ""
    n_fail = len(sv.get("fails") or [])
    return [head + (f"外れ {n_fail}つ" if n_fail else "外れなし") + f"・不明 {len(sv.get('unknowns') or [])}つ"] + out


def ask_draft_text(deal: dict[str, Any], pre: dict[str, Any]) -> str:
    """紹介元へ足りない項目を聞く下書き（未送信。送るのは人が決めてから）。"""
    who = sender_of(deal)
    title = re.sub(r"\s+", " ", str(deal.get("title") or "")).strip()[:60]
    items = "\n".join(f"・{x}" for x in pre.get("ask_items") or [])
    return (
        f"{who['name'] or 'ご担当者'} 様\n\n"
        "お世話になっております。物件のご紹介をありがとうございます。\n"
        f"「{title}」について、検討のために下記を教えていただけますでしょうか。\n\n"
        f"{items}\n\n"
        "資料（販売図面・レントロール等）がございましたら、あわせてお送りいただけますと助かります。\n"
        "お手数をおかけしますが、よろしくお願いいたします。\n\n"
        "（署名）\n"
    )


def save_ask_draft(deal_id: str, text: str) -> str:
    """下書きを非公開の置き場へ保存（.jarvis_state は公開リポに入らない）。"""
    if not text:
        return ""
    ASK_DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    p = ASK_DRAFT_DIR / f"{deal_id}.txt"
    p.write_text(text, encoding="utf-8")
    return str(p)


def card_sections(pre: dict[str, Any]) -> list[str]:
    """Bカードに足す節（最低限の調べ・取れなかった物・やり取り・案）。"""
    facts = pre.get("facts") or {}
    lines: list[str] = ["*■ 最低限の調べ（出どころ付き）*"]
    order = (
        ("location", "所在"), ("station", "交通"), ("kind", "種別"), ("structure", "構造"),
        ("built", "築年"), ("land_area", "土地面積"), ("building_area", "建物面積"), ("layout", "間取り"),
        ("building", "建物"), ("price", "価格"), ("yield", "表面利回り"),
        ("rent_annual", "年間賃料"), ("rent_monthly", "月額賃料"),
    )
    for key, label in order:
        f = facts.get(key)
        if not f:
            continue
        v = f["value"]
        if key == "price":
            pm = price_to_man(v)
            v = _fmt_man(pm) if pm is not None else v
        if key == "built":
            note = seismic_note(built_year(v))
            v = f"{v}（{note}）" if note else v
        lines.append(f"• {label}：{v}〔{f['source']}〕")
    yc = pre.get("yield_calc")
    if yc:
        lines.append(f"• 利回り（計算）：{yc['pct']:g}%〔{yc['basis']}〕")
    lv = pre.get("land_value")
    if lv:
        lines.append(f"• 土地値（概算）：約{lv['value_man']:,}万円・土地値率 {lv['ratio_pct']}%〔{lv['basis']}〕")
    hz = pre.get("hazard")
    if hz:
        slide = hz.get("slide_here") or []
        near = hz.get("slide_near") or []
        s = ("警戒区域に該当（" + "・".join(slide) + "）") if slide else (
            ("地点は外・周辺に" + "・".join(near) + "の警戒区域") if near else "警戒区域の色なし")
        lines.append(
            f"• 洪水（想定最大）：地点 {hz['flood_here']}／周辺{hz['radius_m']}m内の最大 {hz['flood_around_max']}"
            "〔重ねるハザードマップの元データ・町名の代表点。番地で要再確認〕"
        )
        lines.append(f"• 土砂：{s}〔同上〕")
    if len(lines) == 1:
        lines.append("• 取れた材料はありません")
    if pre.get("tried"):
        lines += ["", "*■ 試して取れなかった物*"] + [f"• {t}" for t in pre["tried"][:8]]
    lines += ["", "*■ これまでのやり取り*"]
    lines += pre.get("history") or ["• 見つかった記録はありません"]
    sv = pre.get("sieve_view") or []
    if sv:
        lines += ["", "*■ ふるい線で見ると（目安・振分は変えていません）*", f"• {sv[0]}"]
        lines += [f"• {x}" for x in sv[1:6]]
    lines += ["", "*■ 案*", f"• {pre.get('proposal') or '—'}"]
    if pre.get("ask_items"):
        lines.append("• 紹介元へ聞く項目（下書き・未送信）：" + "／".join(pre["ask_items"]))
    return lines


def compact(pre: dict[str, Any]) -> dict[str, Any]:
    """deals の summary_json.gate_precheck に残す形（判断ページでも読む）。"""
    return {
        "at": pre.get("at"),
        "kind": pre.get("kind"),
        "sufficient": bool(pre.get("sufficient")),
        "missing": pre.get("missing") or [],
        "ask_items": pre.get("ask_items") or [],
        "proposal": pre.get("proposal") or "",
        "lines": [ln.replace("*", "") for ln in card_sections(pre)],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--deal-id", required=True)
    ap.add_argument("--card", action="store_true", help="Bカードの文面（直した形）を出す")
    ap.add_argument("--offline", action="store_true", help="通信しない（取込済みの材料だけ）")
    ap.add_argument("--out", default="", help="結果を書くファイル（省略時は画面）")
    args = ap.parse_args()

    from jarvis_property_gate_lib import classify_lane, format_b_card, sb_client

    sb = sb_client()
    res = sb.table("kurashift_re_deals").select("*").eq("id", args.deal_id).limit(1).execute()
    if not res.data:
        print("deal が見つからない", file=sys.stderr)
        return 1
    deal = res.data[0]
    pre = run_precheck(deal, sb, online=not args.offline)
    if args.card:
        lane = classify_lane(deal)
        if pre["kind"] != KIND_LISTING:
            text = "\n".join(
                ["（Bカードは出さない：物件ではない）", f"題名：{deal.get('title')}", ""] + card_sections(pre)
            )
        else:
            text = format_b_card(deal, lane, include_action_links=False, pre=pre)
            if pre.get("ask_draft"):
                text += "\n\n--- 紹介元へ聞く下書き（未送信） ---\n" + pre["ask_draft"]
    else:
        text = json.dumps(pre, ensure_ascii=False, indent=1, default=str)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"📎 {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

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
  P7b 路線価の調べ  路線価地域／倍率地域（国税庁の索引）と、最寄りの地価公示×0.8 の目安（jarvis_property_gate_land_price.py）
  P7c 画像の読み取り  路線価図の道路の数字・倍率表の宅地の倍率を Mac の文字読み取りで読む（jarvis_property_gate_land_price_image.py）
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
    "multi_listing_digest": "複数の物件をまとめたお知らせメール",
}
# C の理由に出す言い方（物件そのものが無い型は「物件ではない」、まとめメールは別の内訳）
KIND_C_REASON = {"multi_listing_digest": "まとめメール（複数の物件）は1物件として出さない"}
_DIGEST_TITLE = re.compile(r"[(（]\s*(\d+)\s*件\s*[)）]")


def is_multi_listing_digest(title: str) -> bool:
    """件名に「（5件）」のような件数がある、新着・値下げ物件のまとめメールか（2件以上）。"""
    t = nfkc(title)
    m = _DIGEST_TITLE.search(t)
    return bool(m and int(m.group(1)) >= 2 and re.search(r"物件|新着|値下げ", t))


def c_reason(kind: str) -> str:
    return KIND_C_REASON.get(kind) or f"物件ではない（{KIND_LABEL.get(kind, kind)}）"

# 掲載の利回りと計算の差が何ポイント以上で「食い違い」を出すか（config の b_precheck.yield_mismatch）
DEFAULT_YIELD_DIFF_PT = 1.0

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
    # 倍率地域（路線価が無い地域）の時は、上の項目のかわりにこれを聞く（土地値＝固定資産税評価額×倍率）
    "fixed_asset": "土地の固定資産税評価額（固定資産評価証明書か、納税通知書の課税明細の写し）",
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
        "land_price": cfg.get("land_price") if isinstance(cfg.get("land_price"), dict) else {},
        "yield_mismatch": cfg.get("yield_mismatch") if isinstance(cfg.get("yield_mismatch"), dict) else {},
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
    from jarvis_kurashift_mail_not_listing import is_form_receipt, not_listing_reason

    sj = sj_of(deal)
    title = str(deal.get("title") or "")
    body = text if text is not None else str(sj.get("snippet") or "")
    intro = bool(sj.get("kamiooya_intro"))
    if grok_of(deal):  # ホークの調査がある行は物件として扱う
        return KIND_LISTING
    r = not_listing_reason(title, body, is_intro=intro)
    if r:
        return r
    if not intro and is_form_receipt(title, body):
        return "own_form_receipt"
    if not intro and is_multi_listing_digest(title):
        return "multi_listing_digest"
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
    "units": r"総戸数|総室数|戸数|総区画数",
    "occupancy": r"現況|入居状況|入居率|稼働率|稼働状況|空室状況",
    "station": r"交通|最寄り?駅|沿線(?:・駅)?|アクセス",
    # 満室（想定）の年間賃料＝レントロールの合計。現況（入居分だけ）とは分ける
    "rent_annual": r"満室(?:時|想定)?(?:年間)?(?:賃料|収入|家賃|年収)(?:収入)?(?:/月収)?|想定(?:年間)?(?:賃料|収入|家賃)|想定年収"
    r"|年間(?:賃料|家賃)(?:収入)?|(?:賃料|家賃)収入|(?:賃料|家賃)(?:\(年\)|（年）)|年間収入|年収",
    "rent_current": r"現況(?:年間)?(?:賃料|収入|家賃|年収)(?:収入)?|現況年収",
    "rent_monthly": r"月額賃料|月額家賃|賃料\(月\)|家賃\(月\)|月収",
    "route_price": r"(?:相続税)?路線価",
    "deal_type": r"取引態様|取引様態|取引形態",
}
_KIND_WORDS = (
    ("戸建", r"戸建|一戸建|一軒家"),
    ("一棟アパート", r"一棟アパート|1棟アパート|アパート|(?<![A-Za-z])AP(?![A-Za-z])"),
    ("一棟マンション", r"一棟(?:売り)?マンション|1棟(?:売り)?マンション|一棟ビル|ビル"),
    ("区分", r"区分マンション|区分"),
    ("土地", r"売土地|売地"),
)
_STRUCT_WORDS = r"(木造|軽量鉄骨造?|重量鉄骨造?|鉄骨鉄筋コンクリート造?|鉄筋コンクリート造?|鉄骨造|SRC造?|RC造?|S造)"


_PRICE_YIELD = re.compile(
    r"価格\s*/\s*利回り\s*[:：]?\s*((?:\d+(?:\.\d+)?億)?[\d,]*(?:\.\d+)?万?円)(?:\s*/\s*(\d+(?:\.\d+)?)\s*%)?"
)
_AREA_STATION = re.compile(
    r"^[ \t]*(\S{2,4}?[都道府県]\S{1,12}?[市区町村]\S{0,8}?)[ \t]*/[ \t]*(\S[^\n/]{1,30}?駅[^\n/]{0,14}?)[ \t]*$", re.MULTILINE
)
_ALL_LABELS: re.Pattern[str] | None = None


def _join_label_lines(t: str) -> str:
    """見出しだけの行（次の行が値）を「見出し：値」の1行にする。HTML の表から起こした文字向け。"""
    global _ALL_LABELS
    if _ALL_LABELS is None:
        _ALL_LABELS = re.compile(
            r"^\s*(?:" + "|".join(_LABELS.values()) + r"|建物|価格\s*/\s*利回り|価格\s*/|利回り)\s*[:：]?\s*$"
        )
    lines = t.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if _ALL_LABELS.match(ln):
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines):
                nxt = lines[j].strip()
                if _ALL_LABELS.match(nxt):  # 「価格/」「利回り」と見出しが2行に割れている
                    lines[j] = ln.strip() + nxt
                    i = j
                    continue
                out.append(f"{ln.strip()}：{nxt}")
                i = j + 1
                continue
        out.append(ln)
        i += 1
    return "\n".join(out)


def parse_subject_facts(title: str) -> dict[str, str]:
    """件名「新着物件：○県○市／○線○駅／2,500万円 14.2％」の型から 所在・駅・価格・利回り を読む。"""
    t = nfkc(title)
    m = re.search(
        r"物件\s*[:：]\s*([^/]{2,20}?[市区町村郡][^/]{0,10}?)\s*/\s*([^/]{1,30}?)\s*/\s*"
        r"((?:\d+(?:\.\d+)?億)?[\d,]*(?:\.\d+)?万円)(?:\s*(\d+(?:\.\d+)?)\s*%)?",
        t,
    )
    if not m:
        return {}
    out = {"location": m.group(1).strip(), "station": m.group(2).strip(), "price": m.group(3)}
    if m.group(4):
        out["yield"] = m.group(4) + "%"
    if price_to_man(out["price"]) is None:
        out.pop("price")
    return out


def _label_value(text: str, pattern: str) -> str:
    rx = re.compile(_LABEL_HEAD + r"(?:" + pattern + r")" + _LABEL_TAIL, re.MULTILINE)
    for m in rx.finditer(text):
        v = re.sub(r"<[^>]*>", " ", m.group(1)).strip(" 　:：")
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


def yield_number(raw: Any) -> float | None:
    """利回りを % の数で返す。「17.28%」「17.28」「0.1728」のどれでも同じ値になる。"""
    t = nfkc(raw).strip()
    n = pct_of(t)
    if n is not None:
        return n
    m = re.fullmatch(r"(\d+(?:\.\d+)?)", t)
    if not m:
        return None
    v = float(m.group(1))
    return v * 100 if v < 1.5 else v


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
    t = nfkc(clean_text(text)).replace("\r", "")
    t = _join_label_lines(t)
    out: dict[str, str] = {}
    m = _PRICE_YIELD.search(t)  # 「価格/利回り 2,500万円 / 14.2%」の型（健美家など）
    if m:
        out["price"] = m.group(1)
        if m.group(2):
            out["yield"] = m.group(2) + "%"
    m = _AREA_STATION.search(t)  # 「○県○市 / ○線 ○駅 徒歩○分」の型
    if m:
        out["station"] = re.sub(r"\s+", " ", m.group(2)).strip()
    for key, pat in _LABELS.items():
        if key in out:
            continue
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
    if "built" not in out:  # 「築11年の木造」のような書き方
        m = re.search(r"築\s*(\d{1,3})\s*年", t[:1500])
        if m:
            out["built"] = f"築{m.group(1)}年（{datetime.now(JST).year - int(m.group(1))}年ごろ）"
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
    for k in ("rent_annual", "rent_monthly", "rent_current"):
        if k in out and price_to_man(out[k]) is None:
            out.pop(k)
    if "route_price" in out and route_price_tsubo(out["route_price"]) is None:
        out.pop("route_price")
    if "deal_type" in out and not deal_type_of(out["deal_type"]):
        out.pop("deal_type")  # 「取引形態：売買」のような、媒介の区分ではない値
    n = units_of(t)
    if n:
        out["units"] = f"{n}戸"
    elif "units" in out:
        out.pop("units")
    if "layout" in out and not re.search(r"\d\s*(?:S?L?D?K|R)\b|\d(?:LDK|DK|K|R)|ワンルーム", out["layout"]):
        out.pop("layout")  # 「住戸の専有面積：…」のような別の欄・説明文を拾った
    occ = out.get("occupancy", "")
    if occ and not re.search(r"賃貸中|入居|空室|空き|満室|稼働|%|％|自己使用|空家|空き家|居住中|更地|オーナーチェンジ", occ):
        out.pop("occupancy")
    return out


# --- 取引態様（元付か）12/24 松野さん「元付との調整のほうが確度高い」--------------

DEAL_TYPES = ("売主", "専任媒介", "専属専任媒介", "一般媒介", "仲介（区分不明）", "未記載")
DEAL_TYPE_MARK = {
    "売主": "元付（確度高）",
    "専任媒介": "元付（確度高）",
    "専属専任媒介": "元付（確度高）",
    "一般媒介": "元付を探す",
    "仲介（区分不明）": "元付を探す",
}
# 細かい区分から先に当てる（「専属専任」は「専任」より先、「一般」「売主」は「媒介」より先）
_DEAL_TYPE_RX = (
    ("専属専任媒介", r"専属専任"),
    ("専任媒介", r"専任"),
    ("一般媒介", r"一般(?:媒介|仲介)?"),
    ("売主", r"売主|自社物件|当社物件|弊社物件"),
    ("仲介（区分不明）", r"媒介|仲介|代理"),
)
# 見出しの無い本文で読むのは、区分がはっきり書かれた言葉だけ（「売主との直接交渉は禁止」等は拾わない）
_DEAL_TYPE_FREE = (
    ("専属専任媒介", r"専属専任媒介"),
    ("専任媒介", r"(?<!専属)専任媒介"),
    ("一般媒介", r"一般媒介"),
    ("売主", r"(?:当社|弊社)(?:が)?売主|売主物件"),
)


def deal_type_of(raw: Any) -> str:
    """取引態様の書き方を 売主／専任媒介／専属専任媒介／一般媒介／仲介（区分不明）にそろえる。当たらなければ ""。"""
    t = nfkc(raw)
    for name, pat in _DEAL_TYPE_RX:
        if re.search(pat, t):
            return name
    return ""


def deal_type_free(text: str) -> str:
    """見出しが無い本文から、区分がはっきり書かれた言葉だけで読む（冒頭3000字）。"""
    t = nfkc(clean_text(text))[:3000]
    for name, pat in _DEAL_TYPE_FREE:
        if re.search(pat, t):
            return name
    return ""


def deal_type_line(dt: dict[str, Any], *, short: bool = False) -> str:
    """カード・判断ページの1行（値 → 印、未記載なら何を見て取れなかったか）。short は見出しの下の1行用。"""
    v = str(dt.get("value") or "未記載")
    if v == "未記載":
        return "未記載（見た所は下の調べ欄）" if short else f"未記載（{dt.get('note') or '記載が見つからない'}）"
    mark = DEAL_TYPE_MARK.get(v, "")
    return v + (f" → {mark}" if mark else "")


def units_of(text: str) -> int | None:
    """戸数（室数）。「総戸数 4戸」「全6室」「1LDK×4戸・2DK×2戸」「4戸中3戸入居」の型だけ読む。"""
    t = nfkc(text)
    for rx in (
        r"総(?:戸|室|区画)数\s*[:：=]?\s*(\d{1,3})\s*(?:戸|室|区画)?",
        r"(?<![\d.])全\s*(\d{1,3})\s*(?:戸|室|部屋|世帯)",
        r"(?<![\d.])(\d{1,3})\s*(?:戸|室)\s*(?:中|のうち)",
        r"(?<![\d.])(\d{1,3})\s*(?:戸|室|世帯)\s*(?:の)?(?:一棟|1棟|アパート|マンション)",
    ):
        m = re.search(rx, t)
        if m and 0 < int(m.group(1)) < 500:
            return int(m.group(1))
    # 間取りの「1LDK×4戸・2DK×2戸」は足す（同じ行の中だけ）
    for ln in t.split("\n"):
        parts = re.findall(r"\d?[SLDKR]{1,4}\s*[×x✕]\s*(\d{1,3})\s*(?:戸|室|部屋)", ln)
        if parts:
            return sum(int(x) for x in parts)
    return None


def route_price_tsubo(raw: str) -> float | None:
    """路線価を 万円/坪 にする。「8.5万円/㎡」「85,000円/㎡」「28万円/坪」「85千円」（千円/㎡＝路線価図の書き方）。"""
    t = nfkc(raw).replace(" ", "").replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)(万|千)?円?/(㎡|m2|m²|平米|坪)", t)
    if m:
        v = float(m.group(1)) * (1.0 if m.group(2) == "万" else 0.1 if m.group(2) == "千" else 0.0001)
        return v if m.group(3) == "坪" else v * 3.30578
    m = re.search(r"(\d+(?:\.\d+)?)千円", t)  # 路線価図の数字は 千円/㎡
    if m:
        return float(m.group(1)) * 0.1 * 3.30578
    return None


def decode_mail_body(payload: dict[str, Any]) -> str:
    """Gmail の本文を文字にする。文字の版があればそれ、HTML だけなら HTML を文字に起こす（途中で切らない）。"""
    import base64

    plain: list[str] = []
    html: list[str] = []
    stack = [payload]
    while stack:
        p = stack.pop()
        data = (p.get("body") or {}).get("data")
        mime = str(p.get("mimeType") or "").lower()
        if data and not p.get("parts"):
            try:
                txt = base64.urlsafe_b64decode(data).decode("utf-8", "replace")
            except Exception:
                txt = ""
            if "text/plain" in mime:
                plain.append(txt)
            elif "text/html" in mime or not mime:
                html.append(txt)
        stack.extend(p.get("parts") or [])
    text = "\n".join(x for x in plain if x.strip())
    if len(clean_text(text).strip()) < 40:
        text = "\n".join(_html_to_text(x) for x in html)
    text = clean_text(text)[:60000]
    # HTML のメールはリンク先（href）が文字に残らないので、末尾にまとめて残す（掲載ページを探すため）
    hrefs = [u for x in html for u in re.findall(r"(?i)href\s*=\s*[\"']?(https?://[^\"'\s>]+)", x)]
    hrefs = [u for u in dict.fromkeys(hrefs) if u not in text][:40]
    if hrefs:
        text += "\n" + "\n".join(f"[リンク] {u}" for u in hrefs)
    return text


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
        body = decode_mail_body(msg.get("payload") or {})
        return (body, "") if body.strip() else ("", "Gmail の本文が空")
    except Exception as e:  # Gmail に届かない環境（GHA 等）でも止めない
        return "", f"Gmail の全文を読めなかった（{type(e).__name__}）"


# --- P3 掲載URL ------------------------------------------------------------

# 物件ページではないリンク（HTML の宣言・画像・配信停止・会員・問合せ窓口・トップなど）
_URL_JUNK_HOST = re.compile(
    r"(?:^|\.)(?:w3\.org|schemas\.\w+|googleapis\.com|gstatic\.com|google\.com|facebook\.com|twitter\.com|x\.com"
    r"|instagram\.com|line\.me|youtube\.com|apple\.com|microsoft\.com)$",
    re.I,
)
_URL_JUNK_PATH = re.compile(
    r"\.(?:png|jpe?g|gif|svg|css|js|ico|woff2?)(?:$|\?)|/(?:user|users|mypage|member|login|signin|contact|inquiry_form"
    r"|unsubscribe|optout|mailmag|condlist|app/exe|sl|privacy|policy|terms|help|faq)(?:/|$|\?)|/pp0/",
    re.I,
)
# 掲載ページらしい形（ポータルの物件の番号・詳細の型）
_URL_LISTING = re.compile(
    r"/re_\w+|/show\.html|/syuuekibukken/|/bukken|/property|/detail|/estate/|/kodate/|/mansion/|/chuko|/b-\d"
    r"|/nc_\d|/\d{6,}|[?&](?:id|bukken|bk|no)=\w",
    re.I,
)


def _clean_url(u: str) -> str:
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    u = u.split("（")[0].split(" ")[0].rstrip(".,、。)）」>")
    try:
        sp = urlsplit(u)
        q = [(k, v) for k, v in parse_qsl(sp.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
        return urlunsplit((sp.scheme, sp.netloc, sp.path, urlencode(q), ""))
    except Exception:
        return u


def pick_listing_url(text: str) -> str:
    """文の中のリンクから、物件の掲載ページらしい物を1つ選ぶ。無ければ空。"""
    from urllib.parse import urlsplit

    best, best_score = "", 0
    for i, raw in enumerate(re.findall(r"https?://[^\s\"'<>）)」]+", nfkc(text or ""))):
        u = _clean_url(raw)
        try:
            sp = urlsplit(u)
        except Exception:
            continue
        host = (sp.hostname or "").lower()
        if not host or _URL_JUNK_HOST.search(host) or _URL_JUNK_PATH.search(sp.path + ("?" + sp.query if sp.query else "")):
            continue
        if sp.path in ("", "/"):
            continue
        score = 3 if _URL_LISTING.search(sp.path + "?" + sp.query) else 1
        if score > best_score:
            best, best_score = u, score
    return best if best_score >= 2 else ""


def listing_url_of(deal: dict[str, Any], body: str = "") -> str:
    """掲載ページの URL。先の調査の欄 → 元メールの本文 → 取込済みの冒頭 の順に探す。"""
    sj, g = sj_of(deal), grok_of(deal)
    for src in (g, sj):
        for k in ("url", "listing_url", "inquiry_url"):
            v = str(src.get(k) or "").strip()
            if v.startswith("http"):
                return _clean_url(v)
    return pick_listing_url(body) or pick_listing_url(str(sj.get("snippet") or ""))


def _html_to_text(html: str) -> str:
    import html as _html

    t = re.sub(r"(?is)<!--.*?-->", " ", html)
    t = re.sub(r"(?is)<(script|style|noscript|head|title)[^>]*>.*?</\1>", " ", t)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|dd|dt|th|td|h[1-6])>", "\n", t)
    t = re.sub(r"<[^>]*>", " ", t)
    t = re.sub(r"<[^>\n]*$", " ", t)  # 途中で切れたタグの残り
    t = _html.unescape(t).replace("\xa0", " ")
    t = re.sub(r"[ \t　]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t)


def looks_html(text: str) -> bool:
    return bool(re.search(r"(?i)<(html|body|br|div|p|td|table|span|!doctype)\b[^>]*>", text or ""))


def clean_text(text: str) -> str:
    """HTML のメール（改行が <br> の物・Word の HTML など）を文字だけにする。文字のメールはそのまま。"""
    return _html_to_text(text) if looks_html(text) else str(text or "")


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
    # ポータルの「物件情報の見方」（項目の説明）より後ろは読まない（空の欄に説明文を拾わないため）
    cut = re.search(r"物件情報の見方について|情報の見方について解説", text)
    if cut:
        text = text[: cut.start()]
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


def _tile_session() -> Any:
    """タイル用の Session（同じ配信元への接続を使い回す）。一時的な 502/503/504・接続失敗は GET を2回まで取り直す。

    1件ごとに requests.get で開くより、40枚で約3分の1の時間（2026-12-21 requests 還元の試し）。
    """
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    s = requests.Session()
    retry = Retry(
        total=2,
        connect=2,
        read=2,
        status=2,
        backoff_factor=0.5,
        status_forcelist=(502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s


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
                self.getter = _tile_session().get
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


# --- P9b 同じ物件の前の判断 ------------------------------------------------

def town_key(location: str) -> tuple[str, str, str]:
    """(探す時の言葉, 町名の全体〔字・空白なし〕, 番地の先頭の数字)。町名が無ければ ("", "", "")。"""
    t = nfkc(location).replace(" ", "")
    t = re.sub(r"[（(].*$", "", t)
    if not town_level(t):
        return "", "", ""
    t = re.sub(r"^.{2,3}?[都道府県]", "", t, count=1)
    t = re.sub(r"^.+?郡.+?[町村]", "", t, count=1)
    t = re.sub(r"^.+?市", "", t, count=1)
    t = re.sub(r"^[^\d]{1,5}区", "", t, count=1)
    m = re.match(r"[^\d]+", t)
    if not m:
        return "", "", ""
    raw = re.sub(r"^(大字|字)", "", m.group(0))
    num = (re.search(r"\d+", t[m.end():]) or re.search(r"$", "")).group(0)
    head = re.split(r"大字|字", raw)[0]
    full = re.sub(r"大字|字", "", raw)
    key = (head if len(head) >= 3 else full)[:6]
    return (key, full, num) if len(key) >= 2 else ("", "", "")


def _norm_place(text: Any) -> str:
    return re.sub(r"大字|字|\s", "", nfkc(text))


# 番地の全部（「1丁目5番3号」「1-5-3」「10番地の3」）。価格・面積などの数字は番地にしない
_LOT_RX = (
    r"(\d+(?:(?:丁目|番地の|番地|番|の|[-‐‑–—―−ｰ])\d+)*)(丁目)?"
    r"(?![\d.,]|万|億|円|%|㎡|m2|坪|戸|室|年|LDK|DK|K)"
)


def lot_numbers(place: str, full: str) -> set[tuple[int, ...]]:
    """町名の直後に書かれた番地の一覧。丁目までしか無い物は番地に数えない。"""
    out: set[tuple[int, ...]] = set()
    if not full:
        return out
    for m in re.finditer(re.escape(full) + _LOT_RX, place):
        nums = tuple(int(n) for n in re.findall(r"\d+", m.group(1)))
        if len(nums) == 1 and m.group(2):
            continue
        out.add(nums)
    return out


def _city_of(location: Any) -> str:
    t = re.sub(r"^.{2,3}?[都道府県]", "", _norm_place(location), count=1)
    m = re.match(r"[^\d（(]+?郡[^\d（(]+?[町村]|[^\d（(]+?市|[^\d（(]{1,5}?区", t)
    return m.group(0) if m else ""


def price_change_note(price_man: float | None, prior_price: Any, day: str) -> str:
    """前の判断の時と価格が違う時の「前回より◯%下がった（前回 ◯万円・日付）」。違わなければ ""。"""
    try:
        before = float(prior_price)
    except (TypeError, ValueError):
        return ""
    if price_man is None or before <= 0 or abs(before - price_man) <= max(1.0, price_man * 0.01):
        return ""
    pct = abs(price_man - before) / before * 100
    pct_s = f"{pct:.0f}" if pct >= 1 else f"{pct:.1f}"
    move = "下がった" if price_man < before else "上がった"
    when = f"・{day}" if day else ""
    return f"前回より{pct_s}%{move}（前回 {before:,.0f}万円{when}）"


def _prior_verdict(r: dict[str, Any]) -> tuple[str, str, str]:
    """(判断, 理由, 日付)。判断が読めなければ ("", "", "")。"""
    sj = sj_of(r)
    g = grok_of(r)
    gate = sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {}
    dec = str(gate.get("decision") or "")
    inq = str(r.get("inquiry_status") or "none")
    listen = str(g.get("listen_value") or sj.get("listen_value") or "")
    reason = str(g.get("reason_line") or sj.get("reason_line") or "").strip()
    if dec == "no":
        return "見送り（本人の No）", "", _day(gate.get("decided_at") or gate.get("at") or r.get("updated_at"))
    if dec in ("yes", "sent") or inq in ("awaiting_reply", "has_reply", "sending") or sj.get("inquiry_sent_at"):
        return "問合せ済み", "", _day(sj.get("inquiry_sent_at") or r.get("inquiry_sent_at") or r.get("updated_at"))
    if str(r.get("status") or "") in ("pass", "passed", "skip"):
        return "見送り", reason, _day(r.get("updated_at"))
    if listen in ("見送り", "見送り候補", "保留"):
        return f"{listen}（ホークの調査）", reason, _day(r.get("first_seen_at"))
    if listen == "聞く":
        return "聞く価値あり（ホークの調査・未送信）", reason, _day(r.get("first_seen_at"))
    return "", "", ""


# 印（⚠️ ○/○ に見送り済み）に使う判断の強さ。保留・見送り候補は印にしない（やり取りの行には出す）
_PRIOR_RANK = {"見送り（本人の No）": 4, "問合せ済み": 3, "見送り": 2, "見送り（ホークの調査）": 1}


def _prior_flag_text(verdict: str, day: str) -> str:
    return f"同じ物件は {day} に問合せ済み" if verdict == "問合せ済み" else f"同じ物件は {day} に見送り済み"


def _prior_who(verdict: str) -> str:
    m = re.search(r"（(.+)）", verdict)
    return m.group(1) if m else ""


def same_property_history(
    deal: dict[str, Any], sb: Any, *, location: str, price_man: float | None
) -> tuple[list[str], str, list[str], dict[str, str]]:
    """(やり取りの行, カードの頭に出す注意, 試した記録, 印の元〔判断・日付・誰・理由〕)。

    同じ物件の別の行（ホークの調査・前の判定）を探す。印（注意）は「同じ物件」と言い切れる行だけ：
    町名の全体＋番地が一致、または町名の全体が一致して価格も同じ（番地が食い違わない）。
    価格が1%を超えて違う行は、番地の全部（丁目・番・号まで）が一致し、市区町村が食い違わない時だけ
    同じ物件とし、「前回より◯%下がった」を添える（値下げした物件にも前の見送りを出す）。
    1% の線は、番地の無い所在を価格で照らすためと、番地の先頭の数字（丁目のことがある）だけ同じ
    別の物件を拾わないためにある。町名の頭や価格だけで当たった行は「似た物件（同じか確かめられず）」として行に出し、印は付けない。
    見送り済みでも振分は変えない（B のまま出す。2026-12-16 松野さんの決定）。
    """
    key, full, num = town_key(location)
    if not key:
        return [], "", [], {}
    if sb is None:
        return [], "", ["同じ物件の前の判断：DB に届かず未確認"], {}
    try:
        res = (
            sb.table("kurashift_re_deals")
            .select("id,title,status,price_man,inquiry_status,inquiry_sent_at,first_seen_at,updated_at,summary_json")
            .or_(f"title.ilike.%{key}%,summary_json->grok->>location.ilike.%{key}%,summary_json->>location.ilike.%{key}%")
            .order("first_seen_at", desc=True)
            .limit(40)
            .execute()
        )
    except Exception as e:
        return [], "", [f"同じ物件の前の判断：読めなかった（{type(e).__name__}）"], {}
    lines: list[str] = []
    best: dict[str, str] = {}
    best_rank = 0
    my_lots = lot_numbers(_norm_place(location), full)
    my_city = _city_of(location)
    for r in res.data or []:
        if str(r.get("id")) == str(deal.get("id")):
            continue
        place = _norm_place(
            f"{grok_of(r).get('location') or ''} {sj_of(r).get('location') or ''} {r.get('title') or ''}"
        )
        if key not in place:
            continue
        rp = r.get("price_man")
        same_price = (
            price_man is not None and rp not in (None, "") and abs(float(rp) - price_man) <= max(1.0, price_man * 0.01)
        )
        nums = re.findall(rf"{re.escape(full)}(\d+)", place) if full else []
        same_addr = bool(full and full in place and (not num or num in nums))
        same_lot = False
        if len(my_lots) == 1 and lot_numbers(place, full) == my_lots:
            cities = [_city_of(x) for x in (grok_of(r).get("location"), sj_of(r).get("location"))]
            same_lot = not (my_city and any(c and c != my_city for c in cities))
        if not (same_price or same_lot or (same_addr and (price_man is None or rp in (None, "")))):
            continue
        verdict, reason, day = _prior_verdict(r)
        if not verdict:
            continue
        addr_conflict = bool(num and nums and num not in nums)
        sure = (same_addr and bool(num)) or (same_price and bool(full) and full in place and not addr_conflict)
        why = f"：{reason[:70]}" if reason else ""
        ttl = str(r.get("title") or "")[:30]
        change = price_change_note(price_man, rp, day) if same_lot else ""
        if change:
            why = f"・{change}{why}"
        if not sure:
            if len(lines) < 2:
                lines.append(f"• 似た物件（同じ物件か確かめられず）の前の判断：{day} {verdict}{why}〔{ttl}〕")
            continue
        if len(lines) < 2:
            lines.append(f"• ⚠️ 同じ物件の前の判断：{day} {verdict}{why}〔{ttl}〕")
        rank = _PRIOR_RANK.get(verdict, 0)
        if rank > best_rank:
            best_rank = rank
            best = {"verdict": verdict, "day": day, "who": _prior_who(verdict), "reason": reason[:80]}
            if change:
                best["price_change"] = change
    flag = _prior_flag_text(best["verdict"], best["day"]) if best else ""
    if best.get("price_change"):
        flag += f"・{best['price_change']}"
    tried: list[str] = []
    try:  # 物件の町名でやり取り台帳も引く（相手の名前では出ない、こちらから送った分など）
        rows = (sb.rpc("comm_search", {"p_query": key, "p_limit": 5}).execute()).data or []
        if rows:
            r0 = rows[0]
            lines.append(
                f"• やり取り台帳：物件の町名「{key}」で{len(rows)}件（直近 {_day(r0.get('occurred_at'))} "
                f"{'自分から' if r0.get('direction') == 'outbound' else '相手から'}「{str(r0.get('subject') or '')[:28]}」）"
            )
    except Exception as e:
        tried.append(f"やり取り台帳（町名）：読めなかった（{type(e).__name__}）")
    if not lines:
        tried.append(f"同じ物件の前の判断：町名「{key}」で探したが、判断の付いた行は見つからず")
    return lines, flag, tried, best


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
        if out["kind"] == "multi_listing_digest":
            out["proposal"] = (
                "複数の物件をまとめたお知らせメールです。1物件としては判定しません"
                "（中の物件は、1件ずつ届く新着メールの方で判定します）。"
            )
        out["missing"] = ["物件そのもの"]
        return out

    # P2 元メール（全文 → 無ければ取込済みの冒頭）
    body = mail_text
    if body is None and online:
        body, why = fetch_mail_text(deal)
        if why:
            tried.append(f"元メールの全文：{why}。取込済みの冒頭500字だけで読んだ")
    title = str(deal.get("title") or "")
    snip_body = snippet[len(title):] if snippet.startswith(title) else snippet  # 冒頭は題名の写し
    mail_facts = parse_listing_facts(f"{title}\n{body or clean_text(snip_body)}")
    for k, v in mail_facts.items():
        put(k, v, "元メールの本文")
    for k, v in parse_subject_facts(title).items():
        put(k, v, "メールの件名")

    # P3 掲載URL（公開ページ）
    url = listing_url_of(deal, body or "")
    out["listing_url"] = url
    if url:
        from_prior = any(str(src.get(k) or "").startswith("http") for src in (grok_of(deal), sj)
                         for k in ("url", "listing_url", "inquiry_url"))
        out["listing_url_source"] = "先の調査" if from_prior else "元メールの本文"
    page_note = "掲載URLが無い" if not url else ("通信なしの実行で掲載ページは未読" if not online else "")
    if url and online:
        page, why = fetch_listing_page(url, getter=getter)
        if why:
            tried.append(f"掲載ページ：{why}")
            page_note = f"掲載ページは読めなかった（{why}）"
        else:
            page_note = "掲載ページ"
            got = parse_listing_facts(page)
            for k, v in got.items():
                put(k, v, "掲載ページ（公開）")
            if not got:
                tried.append("掲載ページ：開けたが、見出し付きの物件項目（価格・所在など）は読めなかった")
    elif not url:
        tried.append("掲載ページ：メールに掲載URLが無い")

    # P3b 取引態様（元付か）。見出し付きの欄（メール→掲載ページ）、無ければメール本文のはっきりした言葉
    dt_raw = facts.get("deal_type") or {}
    dt_val = deal_type_of(dt_raw.get("value")) if dt_raw else ""
    dt: dict[str, Any] = {"value": dt_val or "未記載"}
    if dt_val:
        dt["source"] = dt_raw["source"]
        if nfkc(dt_raw["value"]).strip() != dt_val:
            dt["raw"] = nfkc(dt_raw["value"]).strip()[:30]
    else:
        free = deal_type_free(body or "")
        if free:
            dt.update(value=free, source="元メールの本文（見出しなし・言葉から）")
    if dt["value"] == "未記載":
        seen_where = ["元メールの本文" if body else "元メールの冒頭500字（全文は読めず）"]
        seen_where.append(page_note if page_note == "掲載ページ" else "")
        looked = "・".join(x for x in seen_where if x)
        dt["note"] = f"{looked}に「取引態様」の欄も、売主・専任・一般の記載も無い" + (
            f"。{page_note}" if page_note and page_note != "掲載ページ" else ""
        )
    else:
        dt["mark"] = DEAL_TYPE_MARK.get(dt["value"], "")
    out["deal_type"] = dt

    # P4 既存の調査（ホーク・117）
    prior, prior_tried = prior_research(deal)
    for k, f in prior.items():
        v = f["value"]
        if k == "yield" and pct_of(v) is None and re.fullmatch(r"\d+(?:\.\d+)?", nfkc(v).strip()):
            n = float(nfkc(v))
            v = f"{n * 100 if n < 1.5 else n:g}%"  # 数字だけの利回りは % を付けて、他の欄と同じ形にする
        put(k, v, f["source"])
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

    # P9b 同じ物件の前の判断（別の行になっているホークの調査・見送り・問合せ済みを探す）
    sp_lines, sp_flag, sp_tried, sp_prior = same_property_history(deal, sb, location=loc, price_man=price)
    if sp_lines:
        out["history"] = (sp_lines + out["history"])[:4]
    out["prior_flag"] = sp_flag
    out["prior"] = sp_prior
    tried += sp_tried

    # P5 地点 / P6 ハザード
    pt: tuple[float, float] | None = None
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
    rp_tsubo: float | None = None
    rp_src = ""
    if rp_raw:
        m = re.search(r"\d[\d,]*(?:\.\d+)?", nfkc(rp_raw))
        rp_tsubo = float(m.group(0).replace(",", "")) if m else None
        rp_src = facts["route_price_tsubo"]["source"]
    elif facts.get("route_price"):
        rp_tsubo = route_price_tsubo(facts["route_price"]["value"])
        rp_src = facts["route_price"]["source"]
    if facts.get("land_appraisal_man") or facts.get("land_ratio"):
        pass
    elif rp_tsubo and land and price:
        val = rp_tsubo * land / 3.30578
        out["land_value"] = {
            "value_man": round(val),
            "ratio_pct": round(val / price * 100),
            "basis": f"路線価 {rp_tsubo:.1f}万円/坪〔{rp_src}〕 × 土地 {land:g}㎡〔{facts['land_area']['source']}〕",
        }
    else:
        land_txt = f"土地面積 {land:g}㎡〔{facts['land_area']['source']}〕は取れた。" if land else ""
        need = [n for n, ok in (("土地面積", land), ("路線価", rp_tsubo), ("価格", price)) if not ok]
        # P7b 路線価地域か倍率地域か（国税庁の索引）と、最寄りの地価公示からの目安（本物の路線価としては扱わない）
        lp_cfg = cfg.get("land_price") or {}
        lp: dict[str, Any] | None = None
        if not rp_tsubo and online and precise and lp_cfg.get("enabled", True):
            try:
                import jarvis_property_gate_land_price as land_price

                if pt is None:
                    pt, _ = geocode(loc, getter=getter)
                lp = land_price.lookup(loc, pt, cfg=lp_cfg, getter=getter, use_cache=getter is None)
                lp_lines, lp_est = land_price.estimate_lines(lp, land, price)
                # P7c 路線価図・倍率表（画像の PDF）を Mac の文字読み取りで読む。読めた値は「画像から読み取り・要確認」
                im = land_price.image_details(lp, land, price, cfg=lp_cfg, getter=getter, use_cache=getter is None)
                lp["nta"].pop("town_names", None)  # 索引の町名の一覧は残さない（大きい）
                lp["tried"] += im["tried"]
                out["land_price"] = lp
                if im["route"] and im["lines"]:  # 図を読めた時は「図は自動で読めない」の行を重ねない
                    lp_lines = [x for x in lp_lines if not x.startswith("• 路線価図：")]
                out["land_price_lines"] = im["lines"] + lp_lines
                out["land_image_read"] = bool(im["lines"])
                out["land_method"] = land_price.method_text(lp)
                if lp_est:
                    out["land_estimate"] = lp_est
                if im["est"]:
                    out["land_image_estimate"] = im["est"]
                if im["route"]:
                    out["land_route_read"] = im["route"]
                if lp["nta"].get("area") == "bairitsu":
                    vals = (im["ratio"] or {}).get("values") or []
                    out["land_bairitsu"] = {"ratio": vals, "read": im["ratio"]}
                    if len(vals) == 1:
                        out["land_method"] = out["land_method"].replace(
                            "固定資産税評価額×倍率", f"固定資産税評価額×{vals[0]}倍・画像から読み取り"
                        )
            except Exception as e:  # 調べの失敗でカードを止めない
                lp = None
                tried.append(f"路線価の目安：調べの途中で止まった（{type(e).__name__}）")
        if lp is not None:
            rp_try = (
                "路線価の数字は 元メール・掲載ページ・ホーク／117 の調査のどれにも無い。"
                + (
                    "国税庁の路線価図・倍率表は画像のため、機械で読んだ値を「画像から読み取り・要確認」として出した"
                    "（前面道路の数字は路線価図か全国地価マップで人が確認）"
                    if out.get("land_image_read")
                    else "国税庁の路線価図は画像で、数字を自動で読めない（前面道路の数字は路線価図か全国地価マップで人が確認）"
                )
                + ("（" + "／".join(lp["tried"]) + "）" if lp["tried"] else "")
            )
        elif not rp_tsubo:
            rp_try = (
                "路線価は 元メール・掲載ページ・ホーク／117 の調査のどれにも書かれていなかった。"
                "国税庁の路線価図と全国地価マップは地図の画像で、数字を自動で読む口が 114 にはまだ無い"
                + (f"（全国地価マップで「{loc}」を引けば出る）" if precise else "（番地までの所在も無い）")
            )
        else:
            rp_try = ""
        tried.append("土地値（路線価×土地面積）：" + land_txt + "・".join(need) + "が無く計算できない。" + rp_try)
        if land and price and not rp_tsubo:
            is_bldg = bool(re.search(r"アパート|AP|マンション|一棟|1棟|ビル", f"{facts.get('kind', {}).get('value', '')} {title}"))
            need_m2 = price / land  # 土地値＝価格になる路線価（万円/㎡）
            out["land_breakeven"] = {
                "m2_man": round(need_m2, 2),
                "tsubo_man": round(need_m2 * 3.30578, 1),
                "target_pct": 150 if is_bldg else 100,
                "target_m2_man": round(need_m2 * (1.5 if is_bldg else 1.0), 2),
            }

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

    # P8c 掲載の利回りの検算（賃料・価格もそろう時）
    mismatch = yield_mismatch(facts, price=price, units=units_count(facts), cfg=cfg.get("yield_mismatch"))
    if mismatch:
        out["yield_mismatch"] = mismatch

    # P8b 戸数・入居・想定利回り（1室分の家賃ではなく、戸数×賃料かレントロールの合計で出す）
    units = units_count(facts)
    out["units"] = units
    occ = occupancy_note(facts, price)
    if occ:
        out["occupancy_note"] = occ
    est, est_tried = estimate_yield(deal, facts, price=price, units=units, location=loc)
    if est:
        out["yield_est"] = est
    tried += est_tried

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
        ask.append("fixed_asset" if out.get("land_bairitsu") else "route_price")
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
    if out.get("land_bairitsu") and ASK_ITEMS["fixed_asset"] in out["ask_items"]:
        # 倍率地域は、材料が揃っていても評価額を聞く下書きを付ける（未送信。送るのは人が決めてから・1通ごと）
        out["ask_draft"] = out["ask_draft"] or ask_draft_text(deal, out)
        out["proposal"] += " 倍率地域のため、土地値は固定資産税評価額×倍率です。評価額を紹介元へ聞く下書きを付けています（未送信）。"
    return out


def yield_mismatch(
    facts: dict[str, dict[str, str]], *, price: float | None, units: int | None, cfg: dict[str, Any] | None = None
) -> dict[str, float] | None:
    """掲載の利回りと、賃料÷価格の計算が大きく違う時だけ {"listed", "calc"}。材料がそろわなければ None。

    賃料は 満室想定・現況・月額×12（1戸の時だけ。1室分の月額で一棟を割らないため）の全部で計算し、
    どれか1つでも掲載に近ければ食い違いにしない（満室想定と現況の違いで知らせないため）。
    """
    cfg = cfg or {}
    if not cfg.get("enabled", True) or not price:
        return None
    raw = nfkc((facts.get("yield") or {}).get("value") or "")
    if re.search(r"\d\s*%?\s*[〜~\-–]\s*\d", raw):  # 幅で書かれた利回りは比べない
        return None
    listed = yield_number(raw) if raw else None
    if listed is None:
        return None
    rents = [price_to_man(facts[k]["value"]) for k in ("rent_annual", "rent_current") if facts.get(k)]
    if units == 1 and facts.get("rent_monthly"):
        mon = price_to_man(facts["rent_monthly"]["value"])
        rents.append(mon * 12 if mon else None)
    calcs = [r / price * 100 for r in rents if r]
    if not calcs:
        return None
    calc = min(calcs, key=lambda c: abs(c - listed))
    if abs(calc - listed) < float(cfg.get("min_diff_pt", DEFAULT_YIELD_DIFF_PT)):
        return None
    return {"listed": round(listed, 2), "calc": round(calc, 2)}


def units_count(facts: dict[str, dict[str, str]]) -> int | None:
    """戸数。読めた「○戸」、無ければ戸建なら1。分からなければ None。"""
    m = re.search(r"\d+", (facts.get("units") or {}).get("value") or "")
    if m:
        return int(m.group(0))
    kind = f"{(facts.get('kind') or {}).get('value', '')} {(facts.get('structure') or {}).get('value', '')}"
    if re.search(r"戸建|一戸建|一軒家", kind) and not re.search(r"一棟|1棟|アパート|マンション|戸建賃貸.*棟", kind):
        return 1
    return None


def occupancy_note(facts: dict[str, dict[str, str]], price: float | None) -> str:
    """入居の目安の1行。現況の賃料÷満室想定の賃料（掲載の「現況：賃貸中」等は入居状況の行に出す）。"""
    parts: list[str] = []
    cur = price_to_man(facts["rent_current"]["value"]) if facts.get("rent_current") else None
    full = price_to_man(facts["rent_annual"]["value"]) if facts.get("rent_annual") else None
    if cur:
        s = f"現況の賃料 年{cur:,.1f}万円"
        if price:
            s += f"（現況利回り {cur / price * 100:.2f}%）"
        if full and full > 0:
            s += f"・満室想定の{cur / full * 100:.0f}%（空室ありの目安）" if cur < full * 0.98 else "・満室想定とほぼ同じ（満室の目安）"
        parts.append(s + f"〔{facts['rent_current']['source']}〕")
    return "／".join(parts)


def _rent_range_man(yi: dict[str, Any]) -> tuple[float, float] | None:
    """yield_info の想定家賃（月・万円）。「5.0〜6.0万円/月」か monthly_rent_yen。"""
    m = re.search(r"(\d+(?:\.\d+)?)\s*[〜~～\-–]\s*(\d+(?:\.\d+)?)", nfkc(yi.get("monthly_rent_range") or ""))
    if m:
        return float(m.group(1)), float(m.group(2))
    if yi.get("monthly_rent_yen") not in (None, ""):
        try:
            v = float(yi["monthly_rent_yen"]) / 10000.0
            return v, v
        except (TypeError, ValueError):
            return None
    return None


def s3_match(deal: dict[str, Any], location: str) -> tuple[str, str]:
    """(ok / mismatch / unverified, S3 の住所)。S3 の調べ（想定家賃の元）が同じ物件の物か、町名で確かめる。"""
    s3 = sj_of(deal).get("s3_investigation")
    if not isinstance(s3, dict):
        return "unverified", ""
    addr = str(s3.get("address") or "")
    _, mine, my_num = town_key(location or "")
    _, theirs, their_num = town_key(addr)
    if not (mine and theirs):
        return "unverified", addr
    if mine in theirs or theirs in mine:
        if my_num and their_num and my_num != their_num:
            return "mismatch", addr
        return "ok", addr
    return "mismatch", addr


def estimate_yield(
    deal: dict[str, Any],
    facts: dict[str, dict[str, str]],
    *,
    price: float | None,
    units: int | None,
    location: str,
) -> tuple[dict[str, Any] | None, list[str]]:
    """想定利回り（年間賃料÷価格）。年間賃料は 想定家賃（1室）×戸数×12 か、レントロールの合計（満室想定の年収）。

    戸数が分からず合計も無い時は出さない（1室分の家賃で計算すると一棟ものが 2% のように見えるため）。
    """
    tried: list[str] = []
    if not price:
        return None, tried
    yi = sj_of(deal).get("yield_info") if isinstance(sj_of(deal).get("yield_info"), dict) else {}
    is_est = str(yi.get("type") or "") == "estimated" or bool(yi.get("yield_range"))
    rng = _rent_range_man(yi) if is_est else None
    src = str(yi.get("source") or "")
    is_total = bool(re.search(r"合計|棟計|全戸|総額", src + str(yi.get("monthly_rent_range") or "")))
    full = price_to_man(facts["rent_annual"]["value"]) if facts.get("rent_annual") else None
    full_src = facts.get("rent_annual", {}).get("source", "")
    other_property = False
    if rng and not is_total:
        state, addr = s3_match(deal, location)
        if state == "mismatch":
            town = town_key(addr)[1] or addr[:20]
            tried.append(
                f"想定利回り（S3 の想定家賃）：S3 の調べは別の物件（{town}）の物で、この物件の家賃に使えないため使わなかった"
            )
            rng = None
            other_property = True
    if rng and is_total:
        return None, tried  # 合計の家賃で出ている（元のまま）
    if rng and units:
        lo, hi = rng[0] * units * 12, rng[1] * units * 12
        y_lo, y_hi = lo / price * 100, hi / price * 100
        rent = f"{rng[0]:g}万円/月" if rng[0] == rng[1] else f"{rng[0]:g}〜{rng[1]:g}万円/月"
        return {
            "range": f"{y_lo:.1f}%" if rng[0] == rng[1] else f"{y_lo:.1f}%〜{y_hi:.1f}%",
            "pct": round(y_lo, 2),
            "basis": f"想定家賃 {rent} × {units}戸 × 12か月 ＝ 年{lo:,.0f}" + ("" if lo == hi else f"〜{hi:,.0f}")
            + f"万円 ÷ 価格 {price:,.0f}万円",
            "source": "S3 の想定家賃（1室）× 戸数",
        }, tried
    if full:
        return {
            "range": f"{full / price * 100:.2f}%",
            "pct": round(full / price * 100, 2),
            "basis": f"満室想定の年間賃料 {full:,.1f}万円〔{full_src}・レントロールの合計〕 ÷ 価格 {price:,.0f}万円",
            "source": "レントロールの合計（満室想定）",
        }, tried
    if rng and not units:
        return {
            "withheld": "戸数不明のため出さない",
            "basis": f"S3 の想定家賃は1室 {rng[0]:g}〜{rng[1]:g}万円/月。戸数が分からず年間賃料を出せない",
        }, tried
    if other_property:  # S3 が別の物件だった（元の想定は出さない）
        return {"withheld": "この物件の想定家賃が無いため出さない", "basis": ""}, tried
    return None, tried


def view_deal(deal: dict[str, Any], pre: dict[str, Any]) -> dict[str, Any]:
    """カード表示用の写し。空の欄だけ、調べで取れた値で埋める（DB の行・ふるいの判定は変えない）。"""
    d = copy.deepcopy(deal)
    sj = d.get("summary_json") if isinstance(d.get("summary_json"), dict) else {}
    d["summary_json"] = sj
    facts = pre.get("facts") or {}

    def val(k: str) -> str:
        return str((facts.get(k) or {}).get("value") or "")

    # 調べ欄と同じ値を、概要・ふるい線の目安・表でも使う（表示用の写しだけ。DB の列は変えない）
    if pre.get("price_man") is not None:
        d["price_man"] = pre["price_man"]
    y = yield_number(val("yield")) if val("yield") else (pre.get("yield_calc") or {}).get("pct")
    if y is not None:
        d["yield_pct"] = y
    g = sj.get("grok") if isinstance(sj.get("grok"), dict) else {}
    for key, fk in (("location", "location"), ("land_area", "land_area")):
        if not (g.get(key) or sj.get(key)) and val(fk):
            sj[key] = val(fk)
    if not g.get("location") and val("location") and val("station"):
        sj["location"] = f"{val('location')}（{val('station')}）"
    if not (g.get("building") or sj.get("building")):
        units = pre.get("units")
        parts = [
            val("kind"), val("structure"), val("built"),
            f"総戸数 {units}戸" if units and val("units") else "",
            f"延床 {val('building_area')}" if val("building_area") else "",
            f"間取り {val('layout')}" if val("layout") else "",
            f"入居 {val('occupancy')}" if val("occupancy") else "",
        ]
        b = " · ".join(p for p in parts if p)
        if b:
            sj["building"] = b
    url = pre.get("listing_url") or ""
    if url and not any(str(src.get(k) or "").startswith("http") for src in (g, sj) for k in ("url", "listing_url")):
        sj["listing_url"] = url
    ye = pre.get("yield_est") or {}
    if ye.get("range"):
        sj["yield_info"] = {
            "type": "estimated",
            "yield_range": ye["range"],
            "label": f"想定 {ye['range']}",
            "monthly_rent_range": ye.get("basis", ""),
            "source": ye.get("source", ""),
        }
    elif ye.get("withheld"):
        sj["yield_info"] = {"type": "withheld", "note": ye["withheld"], "basis": ye.get("basis", "")}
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
        ("built", "築年"), ("units", "戸数"), ("layout", "間取り"), ("land_area", "土地面積"),
        ("building_area", "建物面積（延床）"), ("occupancy", "入居状況"),
        ("building", "建物"), ("price", "価格"), ("yield", "表面利回り"), ("route_price", "路線価"),
        ("rent_annual", "年間賃料（満室想定）"), ("rent_current", "年間賃料（現況）"), ("rent_monthly", "月額賃料"),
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
        if key in ("rent_annual", "rent_current"):
            pm = price_to_man(v)
            v = f"年{pm:,.1f}万円" if pm is not None else v
        lines.append(f"• {label}：{v}〔{f['source']}〕")
    dt = pre.get("deal_type") or {}
    if dt:
        src = dt.get("source") or ""
        raw = f"・表記「{dt['raw']}」" if dt.get("raw") else ""
        lines.append(f"• 取引態様：{deal_type_line(dt)}" + (f"〔{src}{raw}〕" if src else ""))
    if pre.get("listing_url"):
        lines.append(f"• 掲載ページ：{pre['listing_url']}〔{pre.get('listing_url_source') or '元メールの本文'}〕")
    if pre.get("occupancy_note"):
        lines.append(f"• 入居の目安：{pre['occupancy_note']}")
    ym = pre.get("yield_mismatch")
    if ym:
        lines.append(f"• 食い違い：掲載 {ym['listed']:g}% ／ 計算 {ym['calc']:g}%（賃料・値段から）")
    yc = pre.get("yield_calc")
    if yc:
        lines.append(f"• 利回り（計算）：{yc['pct']:g}%〔{yc['basis']}〕")
    ye = pre.get("yield_est") or {}
    if ye.get("range"):
        lines.append(f"• 想定利回り：{ye['range']}〔{ye['basis']}〕")
    elif ye.get("withheld"):
        lines.append(f"• 想定利回り：{ye['withheld']}" + (f"〔{ye['basis']}〕" if ye.get("basis") else ""))
    lv = pre.get("land_value")
    if lv:
        lines.append(f"• 土地値（概算）：約{lv['value_man']:,}万円・土地値率 {lv['ratio_pct']}%〔{lv['basis']}〕")
    be = pre.get("land_breakeven")
    if be:
        lines.append(
            f"• 土地値の目安：路線価が 約{be['m2_man']:g}万円/㎡（約{be['tsubo_man']:g}万円/坪）以上なら土地値≥価格"
            + (f"、目安の{be['target_pct']}%には 約{be['target_m2_man']:g}万円/㎡" if be["target_pct"] != 100 else "")
            + "〔価格 ÷ 土地面積。路線価は未取得〕"
        )
    lines += pre.get("land_price_lines") or []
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
    if pre.get("prior_flag"):
        if (pre.get("prior") or {}).get("price_change"):
            lines.append(f"• {pre['prior_flag']}。前の判断がありますが、Bカードのまま出しています（C には回していません）")
        else:
            lines.append(f"• {pre['prior_flag']}の物ですが、Bカードのまま出しています（C には回していません）")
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
        "prior_flag": pre.get("prior_flag") or "",
        "prior_who": (pre.get("prior") or {}).get("who") or "",
        "prior_reason": (pre.get("prior") or {}).get("reason") or "",
        "view": table_view(pre),
        "lines": [re.sub(r"<[^>]*>", " ", ln.replace("*", "")).strip() if ln.strip() else "" for ln in card_sections(pre)],
    }


def table_view(pre: dict[str, Any]) -> dict[str, Any]:
    """判断ページの表が、調べ欄と同じ値を出すための写し（空の欄を埋めるのに使う）。"""
    v = view_deal({"summary_json": {}}, pre)
    sj = v.get("summary_json") or {}
    out = {
        "price_man": v.get("price_man"),
        "yield_pct": v.get("yield_pct"),
        "structure": v.get("structure"),
        "location": sj.get("location"),
        "land_area": sj.get("land_area"),
        "building": sj.get("building"),
        "land_appraisal_man": sj.get("land_appraisal_man"),
        "hazard_flood": sj.get("hazard_flood"),
        "hazard_landslide": sj.get("hazard_landslide"),
        "url": sj.get("listing_url"),
        "land_method": pre.get("land_method"),
    }
    dt = pre.get("deal_type") or {}
    if dt:
        out["deal_type"] = dt.get("value")
        out["deal_type_mark"] = dt.get("mark")
        out["deal_type_note"] = dt.get("note")
        out["deal_type_source"] = dt.get("source")
    ye = pre.get("yield_est") or {}
    if ye.get("range"):
        out["yield_est_range"] = ye["range"]
        out["yield_est_basis"] = ye.get("basis")
    elif ye.get("withheld"):
        out["yield_est_note"] = ye["withheld"]
    return {k: x for k, x in out.items() if x not in (None, "")}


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
                [f"（Bカードは出さない → C：{c_reason(pre['kind'])}）", f"題名：{deal.get('title')}", ""]
                + card_sections(pre)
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

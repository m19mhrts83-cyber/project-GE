#!/usr/bin/env python3
"""物件問合せの「ふるい線」（114 物件一次判定係 → 511 送信キュー）。

2026-12-05 オーナー決定（大佐経由）。値は config/kurashift_re_inquiry_auto.yaml の
`inquiry_sieve` 1か所にまとめる（コードに基準値を書かない）。

- 全部に合う → A（511 の送信キューへ。#report に1行）
- 1つだけ外れる → B（#consult に Yes/No）／2つ以上外れる → C（報告のみ）
- 1棟もの・材料不足（土地値などが出せない）→ B
- 試し期間（trial.start〜end）の外は自動送信しない（A に合っても B へ）

ここは判定だけ。DB への書き込み・送信はしない。

材料の読み方（2026-12-21 直し。線＝条件の値は変えない）:
調査の結果が項目（summary_json.grok の各欄）に入っていない時は、ホークが書いた
件名・理由1行・結論の行・本文の冒頭から同じ材料を拾う（`sieve_materials`）。
幅で書かれた値は厳しい側（利回り・土地値は低い方、浸水深は深い方）で当てる。
114 の調べ（gate_precheck）や地価公示からの目安は、ここでは使わない。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")

PASS = "pass"
FAIL = "fail"
UNKNOWN = "unknown"

# 設定に無い時の既定（設定ファイルが正。ここは読めた設定の欠けを埋めるだけ）
DEFAULTS: dict[str, Any] = {
    "prefectures": ["愛知", "岐阜", "三重"],
    "area_aliases": [],
    "min_surface_yield_pct": 13.0,
    "detached_max_price_man": 500,
    "land_ratio_min_pct": 100,
    "flood_depth_max_m": 3.0,
    "urbanization_control_keywords": ["市街化調整"],
    "no_rebuild_keywords": ["再建築不可", "再建築できない"],
    "building_always_b": True,
    "trial": {
        "id": "",
        "start": "",
        "end": "",
        "days": 14,
        "auto_daily_cap": 3,
        "auto_weekly_cap": 10,
    },
}

REASON_SIEVE_PASS = "sieve_pass"

_OTHER_PREF = re.compile(r"(北海道|東京都|京都府|大阪府|[一-龥]{2,3}県)")
_BUILDING = re.compile(
    r"一棟|1棟|アパート|(?<![A-Za-z])AP(?![A-Za-z])|共同住宅|ビル|寮|社宅", re.I
)
_DETACHED = re.compile(r"戸建|一戸建|中古住宅|貸家|平屋|古家|テラスハウス|連棟")
_UNIT = re.compile(r"区分|マンション")
_LAND = re.compile(r"売地|土地")
_NONE_WORDS = re.compile(r"該当なし|なし|区域外|対象外|色なし|浸水想定なし")
# 「土地160㎡」「土地値」「土地面積」は土地の話で、売り物の種別（売地）ではない
_LAND_MEASURE = re.compile(r"土地(?:値|面積|\s*(?:約\s*)?[\d,.]+\s*(?:㎡|m2|m²|坪|平米))")
# 建物の欄が1戸の家の書き方（構造か階数＋間取り）なら戸建とみる
_HOUSE_BODY = re.compile(r"木造|鉄骨|RC|造|階建|平屋", re.I)
_HOUSE_LAYOUT = re.compile(r"(?<![\d.])\d{1,2}\s*(?:S?L?D?K)(?![A-Za-z])|ワンルーム", re.I)


def sieve_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """`inquiry_sieve` 節を既定で埋めて返す。cfg が None なら設定ファイルを読む。"""
    if cfg is None:
        from jarvis_kurashift_re_inquiry_rules import load_config

        cfg = load_config()
    raw = (cfg or {}).get("inquiry_sieve")
    raw = raw if isinstance(raw, dict) else {}
    out = {**DEFAULTS, **raw}
    trial = raw.get("trial") if isinstance(raw.get("trial"), dict) else {}
    out["trial"] = {**DEFAULTS["trial"], **trial}
    out["_configured"] = bool(raw)
    return out


def _norm(s: Any) -> str:
    return unicodedata.normalize("NFKC", str(s or ""))


def _grok(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json") if isinstance(deal.get("summary_json"), dict) else {}
    g = sj.get("grok") or sj.get("grok_result") or {}
    return g if isinstance(g, dict) else {}


def _sj(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json")
    return sj if isinstance(sj, dict) else {}


def _pick(deal: dict[str, Any], *keys: str) -> str:
    g, sj = _grok(deal), _sj(deal)
    for k in keys:
        for src in (deal, g, sj):
            v = src.get(k)
            if v not in (None, ""):
                return _norm(v)
    return ""


def _text_blob(deal: dict[str, Any]) -> str:
    g, sj = _grok(deal), _sj(deal)
    parts = [deal.get("title"), deal.get("structure"), sj.get("snippet")]
    parts += [v for v in g.values() if isinstance(v, str)]
    return _norm(" ".join(str(p) for p in parts if p))


def property_kind(deal: dict[str, Any]) -> str:
    """building（1棟もの）／detached（戸建）／unit（区分）／land（土地）／unknown。"""
    body = _pick(deal, "building", "property_type")
    blob = _norm(" ".join(str(x or "") for x in (deal.get("structure"), body, deal.get("title"))))
    if not blob.strip():
        return "unknown"
    if _BUILDING.search(blob) or re.search(r"マンション一棟|一棟マンション", blob):
        return "building"
    if _DETACHED.search(blob):
        return "detached"
    if _UNIT.search(blob):
        return "unit"
    if _LAND.search(_LAND_MEASURE.sub(" ", blob)):
        return "land"
    if _HOUSE_BODY.search(body) and _HOUSE_LAYOUT.search(body):
        return "detached"
    return "unknown"


# --- 材料の拾い（項目に無い時、ホークの書いた文から） ----------------------

_TAG = re.compile(r"<[^>]*>")
_RANGE = r"(?:\s*%?\s*[〜~\-－ー–—]\s*約?\s*(\d+(?:\.\d+)?))?"
# 「表面25%」「表面約14.2%」「表面利回り 13.5〜14%」「利回り：12％」。実質・ネットは表面ではない
_YIELD_TEXT = re.compile(
    r"(?:表面(?:利回り?)?|(?<!実質)(?<!ネット)(?<!NET)(?<!純)利回り)\s*(?:は|[:：])?\s*約?\s*"
    r"(\d+(?:\.\d+)?)" + _RANGE + r"\s*%",
    re.I,
)
_SUBJECT_YIELD = re.compile(r"万円\s*(\d+(?:\.\d+)?)\s*%")
# 「路線価で約1.5倍」「路線価で約1.2〜1.5倍」「路線価で土地値約131〜161%」。公示・倍率地域の書き方は拾わない
_ROUTE_RATIO = re.compile(
    r"路線価(?:ベース)?で(?:は)?\s*(?:土地値)?\s*約?\s*(\d+(?:\.\d+)?)" + _RANGE + r"\s*(倍|%)"
)
_PRICE_OKU = re.compile(r"(?<![\d,.])(\d+(?:\.\d+)?)\s*億\s*(?:(\d{1,3}(?:,\d{3})+|\d{1,4})\s*万)?")
_PRICE_MAN = re.compile(r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d{2,5})(?:\.\d+)?\s*万")
_PRICE_YEN = re.compile(r"(?<![\d,.])(\d{1,3}(?:,\d{3}){2,}|\d{7,})\s*円")
_FLOOD_TOPIC = re.compile(r"洪水|浸水|ハザード")
_OTHER_HAZARD = re.compile(r"土砂|急傾斜|高潮|津波|内水|液状化")
_PENDING = re.compile(r"確認待ち|未確認|未取得|未調査|未確定")


def _grok_notes(deal: dict[str, Any]) -> list[str]:
    """ホークが書いた文（件名・理由1行・結論の行・本文の冒頭）。項目に無い材料を拾う元。"""
    g, sj = _grok(deal), _sj(deal)
    raw = [deal.get("title"), g.get("reason_line"), g.get("listen_note"), sj.get("snippet")]
    return [t for t in (_norm(_TAG.sub(" ", str(x))) for x in raw if x) if t.strip()]


def _low(m: re.Match[str]) -> float:
    a = float(m.group(1))
    return min(a, float(m.group(2))) if m.group(2) else a


def price_text_to_man(text: Any) -> float | None:
    """「1,090万円」「1億2,000万」「1.2億」「13,000,000円」→ 万円。カンマの途中からは拾わない。"""
    t = _norm(text)
    best: tuple[int, float] | None = None
    m = _PRICE_OKU.search(t)
    if m:
        best = (m.start(), float(m.group(1)) * 10000 + (float(m.group(2).replace(",", "")) if m.group(2) else 0.0))
    m = _PRICE_MAN.search(t)
    if m and (best is None or m.start() < best[0]):
        best = (m.start(), float(m.group(1).replace(",", "")))
    if best is None:
        m = _PRICE_YEN.search(t)
        if m:
            best = (m.start(), float(m.group(1).replace(",", "")) / 10000.0)
    return best[1] if best else None


def surface_yield(deal: dict[str, Any]) -> tuple[float | None, str]:
    """(表面利回り %, 出どころ)。列・調査の項目 → ホークの文 → 想定利回り（低い側）の順。"""
    from jarvis_property_gate_lib import _yield_pct_number

    y = _yield_pct_number(deal)
    if y is not None:
        return y, ""
    notes = _grok_notes(deal)
    for t in notes:
        m = _YIELD_TEXT.search(t)
        if m:
            return _low(m), "調査の文から"
    m = _SUBJECT_YIELD.search(_norm(deal.get("title")))
    if m:
        return float(m.group(1)), "件名から"
    yi = _sj(deal).get("yield_info")
    if isinstance(yi, dict) and str(yi.get("type") or "") != "withheld":
        nums = [float(n) for n in re.findall(r"(\d+(?:\.\d+)?)\s*%", _norm(yi.get("yield_range") or ""))]
        if nums:
            return min(nums), "想定の低い側"
    return None, ""


def _flood_from_notes(deal: dict[str, Any]) -> float | None:
    """件名などの「ハザード色なし」「洪水0.5〜1m」から浸水深。確認待ちの書き方は読まない。"""
    depths: list[float] = []
    for t in _grok_notes(deal):
        for seg in re.split(r"[・。\n]", t):
            # 「土砂は色なし」は洪水の話ではない。「色なし（急傾斜が55m先）」の補足は洪水の色なしのまま
            topic = _FLOOD_TOPIC.search(seg) or (
                "色なし" in seg and not _OTHER_HAZARD.search(seg.split("色なし", 1)[0])
            )
            if not topic or _PENDING.search(seg):
                continue
            d = flood_depth_floor_m(seg)
            if d is not None:
                depths.append(d)
    return max(depths) if depths else None


def _land_ratio_from_notes(deal: dict[str, Any]) -> float | None:
    """件名などの「路線価で約1.5倍」から土地値率（%）。幅は低い側。"""
    for t in _grok_notes(deal):
        m = _ROUTE_RATIO.search(t)
        if m:
            v = _low(m)
            return v * 100.0 if m.group(3) == "倍" else v
    return None


def _check_location(deal: dict[str, Any], sc: dict[str, Any]) -> tuple[str, str]:
    loc = " ".join(x for x in (_pick(deal, "location", "address"), _norm(deal.get("area")),
                               _norm(deal.get("title"))) if x)
    for p in sc["prefectures"]:
        if p and p in loc:
            return PASS, p
    for a in sc.get("area_aliases") or []:
        if a and a in loc:
            return PASS, a
    m = _OTHER_PREF.search(loc)
    if m:
        return FAIL, m.group(1)
    return UNKNOWN, "所在が読めない"


def _check_yield(deal: dict[str, Any], sc: dict[str, Any]) -> tuple[str, str]:
    y, src = surface_yield(deal)
    if y is None:
        return UNKNOWN, "表面利回りなし"
    th = float(sc["min_surface_yield_pct"])
    return (PASS if y >= th else FAIL), f"{y:.1f}%" + (f"（{src}）" if src else "")


def _price_man(deal: dict[str, Any]) -> float | None:
    """価格（万円）。列・調査の項目 → 件名の「980万」「1億2,000万」の順。"""
    from jarvis_property_gate_lib import _first_number

    raw = deal.get("price_man")
    if raw in (None, ""):
        raw = _pick(deal, "price_man")
    if raw not in (None, ""):
        if isinstance(raw, str) and re.search(r"[億万円]", _norm(raw)):
            n = price_text_to_man(raw)
            if n is not None:
                return n
        return _first_number(raw)
    return price_text_to_man(deal.get("title"))


def _check_detached_price(deal: dict[str, Any], sc: dict[str, Any], kind: str) -> tuple[str, str]:
    if kind in ("unit", "land"):
        return FAIL, f"戸建でない（{kind}）"
    if kind == "building":
        return FAIL, "1棟もの"
    if kind == "unknown":
        return UNKNOWN, "種別が読めない"
    price = _price_man(deal)
    if price is None:
        return UNKNOWN, "価格なし"
    th = float(sc["detached_max_price_man"])
    return (PASS if price <= th else FAIL), f"{price:g}万"


def _check_keywords(deal: dict[str, Any], words: list[str]) -> tuple[str, str]:
    blob = _text_blob(deal)
    for w in words or []:
        if w and _norm(w) in blob:
            return FAIL, w
    return PASS, "記載なし"


_BAND = re.compile(r"(\d+(?:\.\d+)?)\s*m?\s*[〜~\-－ー–—]\s*(\d+(?:\.\d+)?)\s*m(?![a-z])", re.I)
_OVER = re.compile(r"(\d+(?:\.\d+)?)\s*m\s*以上", re.I)
MAX_PLAUSIBLE_DEPTH_M = 30.0
_UNDER = re.compile(r"(\d+(?:\.\d+)?)\s*m\s*未満", re.I)


def flood_depth_floor_m(text: Any) -> float | None:
    """想定浸水深の「下限」の最大値（m）。0.5〜3.0m 帯は 3m 未満なので 0.5 とみる。

    深さとして読むのは「A〜Bm」の帯・「Xm以上」・「Xm未満」だけ（距離・標高の「約240m」等は読まない）。
    帯が無く「なし」等なら 0.0、読めなければ None。
    """
    s = _norm(text)
    if not s.strip() or s.strip() in ("—", "-"):
        return None
    floors: list[float] = [float(m.group(1)) for m in _BAND.finditer(s)]
    floors += [float(m.group(1)) for m in _OVER.finditer(s)]
    # 「約80–100m から着色」のような距離は深さではない（想定浸水深は 30m 未満）
    floors = [f for f in floors if f < MAX_PLAUSIBLE_DEPTH_M]
    if _UNDER.search(s):
        floors.append(0.0)
    if floors:
        return max(floors)
    if _NONE_WORDS.search(s):
        return 0.0
    return None


def _check_flood(deal: dict[str, Any], sc: dict[str, Any]) -> tuple[str, str]:
    raw = _pick(deal, "hazard_flood")
    depth = flood_depth_floor_m(raw)
    src = ""
    if depth is None:
        depth = _flood_from_notes(deal)
        src = "（調査の文から）"
    if depth is None:
        return UNKNOWN, "浸水深が読めない"
    th = float(sc["flood_depth_max_m"])
    return (FAIL if depth >= th else PASS), f"{depth:g}m{src}"


def _check_land(deal: dict[str, Any], sc: dict[str, Any]) -> tuple[str, str]:
    from jarvis_property_gate_lib import _primary_land_ratio_pct

    try:
        r = _primary_land_ratio_pct(deal)
    except Exception:
        r = None
    src = ""
    if r is None:
        r = _land_ratio_from_notes(deal)
        src = "（調査の文から・路線価）"
    if r is None:
        return UNKNOWN, "土地値が出せない"
    th = float(sc["land_ratio_min_pct"])
    return (PASS if r >= th else FAIL), f"{r:.0f}%{src}"


LABELS = {
    "location": "所在",
    "yield": "表面利回り",
    "detached_price": "戸建の価格",
    "urbanization_control": "市街化調整区域",
    "no_rebuild": "再建築不可",
    "flood": "浸水深",
    "land_value": "土地値",
}


def evaluate_sieve(deal: dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """各条件を pass / fail / unknown で返す（lane は decide_lane で決める）。"""
    sc = sieve_config(cfg)
    kind = property_kind(deal)
    results = {
        "location": _check_location(deal, sc),
        "yield": _check_yield(deal, sc),
        "detached_price": _check_detached_price(deal, sc, kind),
        "urbanization_control": _check_keywords(deal, sc["urbanization_control_keywords"]),
        "no_rebuild": _check_keywords(deal, sc["no_rebuild_keywords"]),
        "flood": _check_flood(deal, sc),
        "land_value": _check_land(deal, sc),
    }
    checks = [
        {"key": k, "label": LABELS[k], "result": r, "detail": d}
        for k, (r, d) in results.items()
    ]
    return {
        "kind": kind,
        "checks": checks,
        "fails": [c["key"] for c in checks if c["result"] == FAIL],
        "unknowns": [c["key"] for c in checks if c["result"] == UNKNOWN],
        "building_always_b": bool(sc.get("building_always_b", True)),
    }


def decide_lane(sv: dict[str, Any]) -> tuple[str, str, str]:
    """(lane, 理由, 理由コード)。To・試し期間は classify_lane 側で見る。"""
    fails = sv["fails"]
    unknowns = sv["unknowns"]

    def names(keys: list[str]) -> str:
        return "・".join(LABELS[k] for k in keys)

    if sv["kind"] == "building" and sv.get("building_always_b", True):
        return "B", "1棟ものは毎回提案（自動にしない）", "sieve_building"
    if len(fails) >= 2:
        return "C", f"ふるい: {len(fails)}つ外れ（{names(fails)}）", "sieve_fail_2plus"
    if len(fails) == 1:
        return "B", f"惜しい: {names(fails)}だけ外れ", "sieve_fail_1"
    if unknowns:
        return "B", f"提案: {names(unknowns)}が不明（自動にしない）", "sieve_unknown"
    return "A", "ふるい合格（全条件に合う）", REASON_SIEVE_PASS


def _parse_day(s: Any) -> date | None:
    s = str(s or "").strip()
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%d").date()


def trial_status(cfg: dict[str, Any] | None = None, *, today: date | None = None) -> dict[str, Any]:
    """試し期間の判定。開始日が空・読めない・期間外は active=False（自動送信しない側）。"""
    sc = sieve_config(cfg)
    t = sc["trial"]
    tid = str(t.get("id") or "").strip()
    today = today or datetime.now(JST).date()
    base: dict[str, Any] = {"active": False, "trial_id": tid, "start": "", "end": ""}
    try:
        base["auto_daily_cap"] = int(t.get("auto_daily_cap") or 0)
        base["auto_weekly_cap"] = int(t.get("auto_weekly_cap") or 0)
        start = _parse_day(t.get("start"))
        end = _parse_day(t.get("end"))
        days = int(t.get("days") or 14)
    except (TypeError, ValueError) as e:
        return {**base, "reason": f"trial_unreadable:{type(e).__name__}"}
    if not sc.get("_configured"):
        return {**base, "reason": "sieve_not_configured"}
    if start is None:
        return {**base, "reason": "trial_not_started"}
    if end is None:
        end = start + timedelta(days=max(days, 1) - 1)
    base.update({"start": start.isoformat(), "end": end.isoformat()})
    if not tid:
        return {**base, "reason": "trial_id_missing"}
    if today < start:
        return {**base, "reason": "trial_before_start"}
    if today > end:
        return {**base, "reason": "trial_ended"}
    return {**base, "active": True, "reason": ""}


def format_report_line(deal: dict[str, Any], trial_id: str, job_id: Any) -> str:
    """#report の1行（自動で送信キューへ積んだ時）。"""
    title = str(deal.get("title") or "物件").replace("[Grok調査]", "").strip()[:40]
    y, _ = surface_yield(deal)
    price = _price_man(deal)
    bits = []
    if y is not None:
        bits.append(f"表面{y:.1f}%")
    if price is not None:
        bits.append(f"{price:g}万")
    extra = "・".join(bits)
    return (
        f"【114 物件一次判定：ふるいで自動問合せ】✅済｜{title}"
        + (f"（{extra}）" if extra else "")
        + f"｜試し={trial_id}・job={job_id}"
    )

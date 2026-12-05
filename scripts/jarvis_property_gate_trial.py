"""114 の戸建問合せ試行。既存 Tier3 定時の判定とは別の入口。"""
from datetime import date, datetime
from decimal import Decimal
import re
import unicodedata
from zoneinfo import ZoneInfo

from jarvis_kurashift_re_inquiry_rules import is_orca_source, load_config

SOURCE = "gate_114_detached_trial"
JST = ZoneInfo("Asia/Tokyo")


def trial_mode(today=None):
    trial = load_config().get("property_gate_trial") or {}
    today = today or datetime.now(JST).date()
    try:
        start = date.fromisoformat(trial["start"])
        end = date.fromisoformat(trial["end"])
    except (ValueError, TypeError, KeyError):
        return "outside"
    if not start <= today <= end or (end - start).days != 13:
        return "outside"
    return "live" if trial.get("live_send") is True else "preview"


def number(raw, suffix=""):
    text = unicodedata.normalize("NFKC", str(raw)).strip()
    if suffix and text.endswith(suffix):
        text = text[:-len(suffix)].strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", text):
        return None
    return Decimal(text.replace(",", ""))


def below_flood_limit(text):
    if text in ("区域外", "浸水なし", "なし", "該当なし"):
        return True
    depth = number(text, "m")
    if depth is not None:
        return depth < 3
    bound = re.fullmatch(r"(?:(\d+(?:\.\d+)?)m?(?:以上[~〜-]?|[~〜-]))?(\d+(?:\.\d+)?)m未満", text)
    if not bound:
        return False
    upper = Decimal(bound[2])
    return upper <= 3 and (bound[1] is None or Decimal(bound[1]) < upper)


def classify_trial(deal, legacy):
    from jarvis_property_gate_lib import grok_of, sj_of, inquiry_done, inquiry_action, _route_price_tsubo_man, _area_m2

    g, sj = grok_of(deal), sj_of(deal)

    def field(*keys):
        for key in keys:
            for row in (deal, g, sj):
                if row.get(key) not in (None, ""):
                    return unicodedata.normalize("NFKC", str(row[key])).strip()
        return ""

    def labeled(label):
        # 旧取込分は、保存済み本文に明記された項目だけを拾う。
        for key in ("body", "snippet"):
            match = re.search(rf"(?m)^\s*[-*]?\s*{label}\s*[:：][ \t]*([^\r\n]+)$", field(key))
            if match:
                return match[1].strip()
        return ""

    def lane(value, reason):
        return {**legacy, "lane": value, "reason": reason, "trial": True,
                "auto_send": value == "A"}

    if is_orca_source(deal):
        return lane("B", "117代行・Yes待ち")
    if (inquiry_done(deal) or deal.get("inquiry_sent_at") or sj.get("portal_sent")
            or inquiry_action(deal) in ("portal_sent", "investigate_only")):
        return lane("C", "問合せ済み・見送り・調査のみ")
    kind = " ".join(field(k) for k in ("property_type", "building_type", "building", "structure"))
    kind += " " + labeled("種別")
    if re.search(r"一棟|[1１]棟|アパート|共同住宅|\bAP\b", kind + " " + field("title"), re.I):
        return lane("B", "1棟もの・個別判断")

    area = field("prefecture", "location", "area")
    price = number(field("price_man_raw", "price_man"), "万円")
    stated_pct = field("表面利回り_%") or labeled("表面利回り_%")
    raw_yield = stated_pct or field("yield_pct", "surface_yield_pct", "gross_yield_pct", "表面利回り")
    gross = number(raw_yield, "%")
    if gross is not None and not stated_pct and "%" not in raw_yield and gross < 1:
        gross *= 100
    zone = field("city_planning", "urban_planning", "zoning", "都市計画") or labeled("都市計画")
    rebuild = field("rebuildable", "rebuildability", "再建築") or labeled("再建築(?:可否)?")
    flood = field("flood_depth_m", "hazard_flood")
    other_depths = [field(k) for k in ("hazard_flood", "hazard_inland", "hazard_storm_surge")]
    evidence = " ".join(str(row.get(k) or "") for row in (deal, g, sj)
                        for k in ("title", "notes", "snippet", "body"))
    tests = {
        "所在": area.startswith(("愛知県", "岐阜県", "三重県")) or area in ("愛知", "岐阜", "三重"),
        "戸建": bool(re.search("戸建", kind)) and not re.search("区分|マンション|共同住宅", kind),
        "価格": price is not None and 0 < price <= 500,
        "表面利回り": gross is not None and gross >= 13,
        "都市計画": zone in ("市街化区域", "非線引き区域", "都市計画区域外", "非線引き都市計画区域")
                    and "市街化調整" not in legacy.get("eval", {}).get("badges", [])
                    and "市街化調整区域" not in evidence,
        "再建築": rebuild in ("True", "可", "可能", "再建築可", "再建築可能")
                  and not re.search("再建築不可|再建築できない", evidence),
        "浸水": below_flood_limit(flood) and all(below_flood_limit(v) for v in other_depths if v),
    }
    misses = [k for k, ok in tests.items() if not ok]
    if misses:
        return lane("C" if len(misses) > 1 else "B", "条件外・不明：" + "、".join(misses))

    appraisal = number(field("land_appraisal_man"), "万円")
    ratio = number(field("land100_ratio", "land100"), "%")
    raw_area = field("land_area")
    area_m2 = _area_m2(raw_area) if re.fullmatch(r"[0-9,.]+\s*(?:m2|平米|坪)?", raw_area) else None
    unit = _route_price_tsubo_man(field("route_price_tsubo"))
    if not (appraisal or ratio or (area_m2 and unit)):
        return lane("B", "土地値不明")
    ev = legacy["eval"]
    if not ev.get("has_to") or ev.get("inquiry_channel") != "agent_email" or any(
        str(r).startswith(("instant_death=", "uketsuke_shuryo", "inquiry_status=", "channel=", "status=", "auto_pass=", "inquiry_not_ready="))
        for r in ev.get("reasons", [])
    ):
        return lane("B", "送信先・送信条件の確認")
    if trial_mode() == "outside":
        return lane("B", "試行期間外・Yes待ち")
    return lane("A", "ふるい適合")

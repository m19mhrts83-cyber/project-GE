#!/usr/bin/env python3
"""空室の日数と近所の募集家賃を見張る（アイテム500・手動実行版）。

物件名・金額・退去日・検索URLはコードに書かない。すべて OneDrive 側の設定ファイルから読む。
  設定: <OneDrive 215>/C2_ルーティン作業/27_空室と相場の見張り/config.json
  出力: 同フォルダの data/ （一覧 CSV・実行記録 JSON）と 週報/ （週報の下書き md）

取得は週1回・数ページだけ。ページの間は設定の wait_seconds 秒（既定 5 秒）あける。
ブラウザは headless の Chromium（Playwright）。ログイン・フォーム送信はしない。
送信・投稿はしない（週報は下書きファイルを書くだけ）。

  ~/git-repos/.venv/bin/python scripts/vacancy_rent_watch.py            # 取得して週報下書きまで
  ~/git-repos/.venv/bin/python scripts/vacancy_rent_watch.py --report-only data/2026-12-19_listings.csv
  ~/git-repos/.venv/bin/python scripts/vacancy_rent_watch.py --sites suumo,homes
"""

from __future__ import annotations

import argparse
import csv
import html as htmllib
import json
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
ONEDRIVE_215 = Path("~/Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部").expanduser()
WATCH_DIR = ONEDRIVE_215 / "C2_ルーティン作業" / "27_空室と相場の見張り"
DEFAULT_CONFIG = WATCH_DIR / "config.json"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
SITE_LABELS = {"suumo": "SUUMO", "homes": "LIFULL HOME'S", "athome": "アットホーム", "uchicomi": "ウチコミ！"}

CSV_FIELDS = [
    "site", "building", "address", "station", "age", "floor", "rent", "admin_fee",
    "layout", "area_m2", "url", "near",
]


@dataclass
class Listing:
    site: str
    building: str = ""
    address: str = ""
    station: str = ""
    age: str = ""
    floor: str = ""
    rent: int | None = None
    admin_fee: int | None = None
    layout: str = ""
    area_m2: float | None = None
    url: str = ""
    near: bool = False

    @property
    def total(self) -> int | None:
        if self.rent is None:
            return None
        return self.rent + (self.admin_fee or 0)


@dataclass
class SiteResult:
    site: str
    pages: list[dict] = field(default_factory=list)
    listings: list[Listing] = field(default_factory=list)
    error: str = ""


# ---------- 文字の整え ----------

_Z2H = str.maketrans("０１２３４５６７８９．，ＬＤＫＳＲＪ", "0123456789.,LDKSRJ")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(s or "").translate(_Z2H)).strip()


def strip_tags(h: str) -> str:
    h = re.sub(r"<(script|style|svg|noscript)[\s\S]*?</\1>", " ", h, flags=re.I)
    h = re.sub(r"<!--[\s\S]*?-->", " ", h)
    h = re.sub(r"<[^>]+>", " | ", h)
    t = norm(h)
    t = re.sub(r"(\s*\|\s*)+", " | ", t)
    return t.strip(" |")


def flat(s: str) -> str:
    return re.sub(r"\s+", " ", norm(s).replace("|", " "))


def yen_from_man(s: str) -> int | None:
    m = re.search(r"([\d.]+)\s*万円", flat(s))
    return int(round(float(m.group(1)) * 10000)) if m else None


def yen_plain(s: str) -> int | None:
    s = flat(s).strip()
    if re.fullmatch(r"[-‐－ー―なし無\s]*", s or "-"):
        return 0
    m = re.search(r"([\d,]+)\s*円", s)
    return int(m.group(1).replace(",", "")) if m else None


LAYOUT_RE = re.compile(r"(ワンルーム|\d+S?L?D?K|\d+R)")
AREA_RE = re.compile(r"([\d.]+)\s*(?:m²|m2|㎡|m\s*\|?\s*2)")


def layout_of(s: str) -> str:
    m = LAYOUT_RE.search(flat(s))
    return m.group(1) if m else ""


def area_of(s: str) -> float | None:
    m = AREA_RE.search(flat(s))
    return float(m.group(1)) if m else None


def grab(pattern: str, h: str) -> str:
    m = re.search(pattern, h, flags=re.S)
    return strip_tags(m.group(1)) if m else ""


def split_blocks(h: str, marker: str) -> list[str]:
    idx = [m.start() for m in re.finditer(marker, h)]
    return [h[a:b] for a, b in zip(idx, idx[1:] + [len(h)])]


# ---------- サイト別の読み取り（HTML → Listing） ----------

def parse_suumo(h: str, base: str = "https://suumo.jp/") -> list[Listing]:
    out: list[Listing] = []
    for blk in split_blocks(h, r'<div class="cassetteitem">'):
        building = grab(r'cassetteitem_content-title">(.*?)</div>', blk)
        address = grab(r'cassetteitem_detail-col1">(.*?)</li>', blk)
        station = grab(r'cassetteitem_detail-text">(.*?)</div>', blk)
        age = grab(r'cassetteitem_detail-col3">\s*<div>(.*?)</div>', blk)
        for row in split_blocks(blk, r'<tr class="js-cassette_link"')[0:]:
            if 'js-cassette_link' not in row[:60]:
                continue
            rent = yen_from_man(grab(r'cassetteitem_price--rent">(.*?)</li>', row))
            if rent is None:
                continue
            link = re.search(r'href="(/chintai/jnc_[^"]+)"', row)
            floor = re.search(r"<td>\s*(\d+-?\d*階|B\d+階)\s*</td>", row)
            out.append(Listing(
                site="suumo", building=building, address=address, station=station, age=age,
                floor=floor.group(1) if floor else "",
                rent=rent,
                admin_fee=yen_plain(grab(r'cassetteitem_price--administration">(.*?)</span>', row)),
                layout=layout_of(grab(r'cassetteitem_madori">(.*?)</span>', row)),
                area_m2=area_of(grab(r'cassetteitem_menseki">(.*?)</span>', row) + "m2"),
                url=urljoin(base, link.group(1)) if link else "",
            ))
    return out


def parse_homes(h: str, base: str = "https://www.homes.co.jp/") -> list[Listing]:
    out: list[Listing] = []
    for blk in split_blocks(h, r'<div class="mod-mergeBuilding--rent'):
        building = grab(r'class="bukkenName[^"]*">(.*?)</span>', blk)
        address = grab(r"<th>所在地</th>\s*<td>(.*?)</td>", blk)
        station = grab(r'prg-stationText">(.*?)</span>', blk)
        age = grab(r"<th>築年数/階数</th>\s*<td>(.*?)</td>", blk)
        for row in split_blocks(blk, r"<tr data-href="):
            price = grab(r'<td class="price">(.*?)</td>', row)
            rent = yen_from_man(price)
            if rent is None:
                continue
            fee = re.search(r"万円\s*\|?\s*/\s*\|?\s*([\d,]+円|-)", price)
            layout_cell = grab(r'<td class="layout"[^>]*>(.*?)</td>', row)
            url = re.match(r'<tr data-href="([^"]+)"', row)
            out.append(Listing(
                site="homes", building=building, address=address, station=station, age=age,
                floor=grab(r'roomKaisuu">(.*?)</li>', row),
                rent=rent,
                admin_fee=yen_plain(fee.group(1)) if fee else None,
                layout=layout_of(layout_cell), area_m2=area_of(layout_cell),
                url=urljoin(base, url.group(1)) if url else "",
            ))
    return out


def parse_athome(h: str, base: str = "https://www.athome.co.jp/") -> list[Listing]:
    out: list[Listing] = []
    h = re.sub(r' _ngcontent-[a-z0-9-]+=""', "", h)
    for blk in split_blocks(h, r'<div class="property-card[ "]'):
        building = grab(r'<h2 class="property-title">(.*?)</h2>', blk)
        building = re.sub(r"\s*\d+階建$", "", building)
        address = grab(r'info-item--location">(.*?)</li>', blk)
        station = grab(r'info-item--station">\s*<p>(.*?)</p>', blk)
        age = grab(r'info-item--type">(.*?)</li>', blk)
        for row in split_blocks(blk, r'<div class="room-info-section">'):
            price = grab(r'<li class="room-info-item price">(.*?)</li>', row)
            rent = yen_from_man(price)
            if rent is None:
                continue
            parts = [p.strip() for p in price.split("|") if p.strip()]
            fee = parts[-1] if parts and "万円" not in parts[-1] else ""
            ls = grab(r'<li class="room-info-item layout-size">(.*?)</li>', row)
            link = re.search(r'href="(/chintai/\d+/)', row)
            out.append(Listing(
                site="athome", building=building, address=address, station=station, age=age,
                floor=grab(r'room-number">(.*?)</li>', row),
                rent=rent, admin_fee=yen_plain(fee) if fee else None,
                layout=layout_of(ls), area_m2=area_of(ls),
                url=urljoin(base, link.group(1)) if link else "",
            ))
    return out


def parse_uchicomi(h: str, base: str = "https://uchicomi.com/") -> list[Listing]:
    out: list[Listing] = []
    for blk in split_blocks(h, r'<div class="new_roomlist">'):
        building = grab(r"<th>建物名</th>\s*<td>(.*?)</td>", blk)
        address = grab(r"<th>住所</th>\s*<td>(.*?)</td>", blk)
        station = grab(r"<th>最寄駅</th>\s*<td>(.*?)</td>", blk)
        age = grab(r"<th>築年月、所在階</th>\s*<td>(.*?)</td>", blk)
        room = blk[blk.find('<div class="room">'):] if '<div class="room">' in blk else ""
        for row in split_blocks(room, r'<tr class="line">'):
            link = re.search(r'href="(/chintai/[^"]+/r\d+/)"', row)
            body = row.split("</tr>", 1)[1] if "</tr>" in row else row  # 1行目は部屋名とボタン
            tds = re.findall(r"<td[^>]*>(.*?)</td>", body, flags=re.S)
            if len(tds) < 4:
                continue
            rent = yen_plain(strip_tags(tds[0]))
            if not rent:
                continue
            lay = strip_tags(tds[3])
            out.append(Listing(
                site="uchicomi", building=building, address=address, station=station, age=age,
                floor=grab(r'<a href="[^"]+">(.*?)</a>', row),
                rent=rent, admin_fee=yen_plain(strip_tags(tds[1])),
                layout=layout_of(lay), area_m2=area_of(lay),
                url=urljoin(base, link.group(1)) if link else "",
            ))
    return out


PARSERS: dict[str, Callable[[str], list[Listing]]] = {
    "suumo": parse_suumo, "homes": parse_homes, "athome": parse_athome, "uchicomi": parse_uchicomi,
}


CHALLENGE_MARKERS = ("認証にご協力ください", "captcha", "CAPTCHA", "アクセスが集中", "Access Denied")


def is_challenge(title: str, content: str) -> bool:
    """ロボット確認・アクセス拒否の画面か。一覧の部品が無い時だけ本文も見る。"""
    if any(m in (title or "") for m in CHALLENGE_MARKERS):
        return True
    head = content[:20000]
    return "万円" not in content and any(m in head for m in CHALLENGE_MARKERS)


def site_status(r: SiteResult) -> tuple[str, str]:
    """サイトの取れ方。("ok"|"partial"|"failed"|"off", 説明)。

    途中のページで止まった（HTTP 4xx・ロボット確認・例外）時は件数が0でなくても partial。
    2026-12-25: 2ページ目で HTTP 405 が出て途中までの件数になったが、合計が0件でないので
    失敗として出ていなかった（アイテム500・300 隊長）。
    """
    if not r.error:
        return "ok", "取得できた"
    if r.error == "設定で停止中":
        return "off", r.error
    got = [p for p in r.pages if p.get("rows")]
    why = r.error
    if why.startswith("HTTP 4"):
        why += "（先方がこの取り方を断った可能性。回避はしない）"
    if got and r.listings:
        return "partial", f"途中まで（{len(got) + 1}ページ目で止まった: {why}）"
    return "failed", f"取れなかった（{why}）"


def incomplete_sites(results: list[SiteResult]) -> list[tuple[SiteResult, str, str]]:
    """週報・ログで警告するサイト（途中まで・取れなかった）。設定で止めたサイトは含めない。"""
    out = []
    for r in results:
        kind, text = site_status(r)
        if kind in ("partial", "failed"):
            out.append((r, kind, text))
    return out


# ---------- 絞り込み・集計 ----------

def matches(l: Listing, flt: dict) -> bool:
    if l.rent is None:
        return False
    layouts = flt.get("layouts") or []
    if layouts and l.layout not in layouts:
        return False
    if l.area_m2 is None:
        return False
    if l.area_m2 < float(flt.get("area_min", 0)) or l.area_m2 > float(flt.get("area_max", 9999)):
        return False
    if is_own(l, flt):
        return False
    city = flt.get("address_contains")
    if city and city not in norm(l.address):
        return False
    return True


def is_own(l: Listing, flt: dict) -> bool:
    """自分の部屋の募集は相場から外す（設定 exclude_address_contains）。"""
    addr = re.sub(r"\s", "", norm(l.address))
    return any(x and x in addr for x in flt.get("exclude_address_contains", []))


def is_near(l: Listing, flt: dict) -> bool:
    addr = norm(l.address)
    st = norm(l.station)
    return any(t in addr for t in flt.get("near_towns", [])) or any(
        s in st for s in flt.get("near_stations", [])
    )


def dedup_key(l: Listing) -> tuple:
    addr = re.sub(r"[\s丁目番地号\-－‐]", "", norm(l.address))
    addr = re.sub(r"\d+$", "", addr)
    return (addr, l.layout, round(l.area_m2 or 0, 0), l.rent, l.admin_fee or 0)


def dedup(ls: list[Listing]) -> list[Listing]:
    seen: dict[tuple, Listing] = {}
    for l in ls:
        seen.setdefault(dedup_key(l), l)
    return list(seen.values())


def stats(values: list[int]) -> dict | None:
    if not values:
        return None
    v = sorted(values)
    q = statistics.quantiles(v, n=4, method="inclusive") if len(v) >= 2 else [v[0], v[0], v[0]]
    return {"n": len(v), "median": int(statistics.median(v)), "min": v[0], "max": v[-1],
            "q1": int(q[0]), "q3": int(q[2])}


def vacancy_days(move_out: str, today: date) -> int:
    return (today - date.fromisoformat(move_out)).days


def yen(n: int | None) -> str:
    return "—" if n is None else f"{n:,}円"


def signed(n: int) -> str:
    return f"{'+' if n > 0 else ''}{n:,}円"


def build_report(cfg: dict, results: list[SiteResult], listings: list[Listing], today: date,
                 run_id: str, own_found: list[Listing] | None = None,
                 alert_lines: list[str] | None = None) -> str:
    flt = cfg["filter"]
    lines = [f"# 空室と近所の募集家賃 週報（下書き） {today.isoformat()}", "",
             f"run_id: {run_id}／この下書きはファイルに書いただけ。送信・投稿はしていない。",
             "目安の判定は 0 の表だけ。ほかは比べた事実だけを並べる。", ""]
    lines += alert_lines or []
    bad = incomplete_sites(results)
    if bad:
        lines += [f"## ⚠ 取れなかったサイト（{len(bad)}／{len(results)}サイト）", ""]
        for r, _kind, text in bad:
            lines.append(f"- {SITE_LABELS.get(r.site, r.site)}: {text}。読めた部屋 {len(r.listings)} 件")
        lines += ["", "下の件数と相場は、取れた分だけで計算している（全件ではない）。", ""]

    lines += ["## 1. 空室の日数", "", "| 部屋 | 退去日 | 今日までの空室日数 | 退去日の出どころ |", "|---|---|---|---|"]
    for u in cfg.get("units", []):
        lines.append(f"| {u['name']} | {u['move_out']} | {vacancy_days(u['move_out'], today)}日 | {u.get('move_out_source', '')} |")
    lines.append("")

    cond = (f"{flt.get('address_contains', '')}・{'/'.join(flt.get('layouts', []))}・"
            f"{flt.get('area_min')}〜{flt.get('area_max')}㎡")
    lines += ["## 2. 集めた件数（サイト別）", "", f"条件: {cond}", "",
              "| サイト | 見たページ | 一覧から読めた部屋 | 条件に合う部屋 | 状態 |", "|---|---|---|---|---|"]
    for r in results:
        raw = sum(p.get("rows", 0) for p in r.pages)
        hit = sum(1 for l in listings if l.site == r.site)
        state = site_status(r)[1]
        lines.append(f"| {SITE_LABELS.get(r.site, r.site)} | {len(r.pages)} | {raw} | {hit} | {state} |")
    uniq = dedup(listings)
    near = [l for l in uniq if l.near]
    if own_found:
        where = "、".join(sorted({SITE_LABELS.get(l.site, l.site) for l in own_found}))
        lines += ["", f"自分の部屋の募集が {len(own_found)} 件見つかった（{where}）。相場の計算からは外した。"]
    lines += ["", f"{len(results)}サイト合計 {len(listings)} 件{'（取れなかったサイトあり）' if bad else ''}。住所・間取り・面積・家賃・管理費が同じものを1件にまとめると {len(uniq)} 件"
              f"（うち近隣 {len(near)} 件）。", ""]

    def block(title: str, ls: list[Listing]) -> list[str]:
        out = [f"### {title}（{len(ls)}件）", ""]
        rs = stats([l.rent for l in ls if l.rent])
        ts = stats([l.total for l in ls if l.total])
        if not rs:
            return out + ["該当なし。", ""]
        out += ["| 指標 | 家賃のみ | 家賃＋管理費 |", "|---|---|---|"]
        for k, name in (("median", "中央値"), ("min", "最小"), ("q1", "下位25%"), ("q3", "上位25%"), ("max", "最大")):
            out.append(f"| {name} | {yen(rs[k])} | {yen(ts[k] if ts else None)} |")
        out.append("")
        for u in cfg.get("units", []):
            fee = u.get("common_fee", 0)
            for label, rent in u.get("rents", {}).items():
                out.append(f"- {u['name']} {label}: 家賃 {yen(rent)}（中央値との差 {signed(rent - rs['median'])}）／"
                           f"家賃＋共益費 {yen(rent + fee)}（中央値との差 {signed(rent + fee - ts['median'])}）")
                lower = sum(1 for l in ls if l.total is not None and l.total < rent + fee)
                out.append(f"  - 家賃＋管理費が {yen(rent + fee)} より安い募集: {lower}件／{len(ls)}件")
        out.append("")
        return out

    lines += ["## 3. 近所の募集家賃と比べた事実", ""]
    lines += block("近隣（設定の町名・駅に当たるもの）", near)
    lines += block("緑区全体（同じ間取り・広さ）", uniq)
    lines += ["## 4. 近隣の募集一覧（安い順）", "",
              "| サイト | 建物 | 所在地 | 間取り | 面積 | 家賃 | 管理費 |", "|---|---|---|---|---|---|---|"]
    for l in sorted(near, key=lambda x: (x.total or 0)):
        lines.append(f"| {SITE_LABELS.get(l.site, l.site)} | {l.building} | {l.address} | {l.layout} | "
                     f"{l.area_m2}㎡ | {yen(l.rent)} | {yen(l.admin_fee)} |")
    lines += ["", "## 5. 注意", "",
              "- 掲載中の募集の家賃で、成約の家賃ではない。同じ部屋が複数サイトにあるため、まとめ直しの数え方で件数が変わる。",
              "- 近隣の範囲は config.json の near_towns / near_stations による（仮置き。広げる・狭めるは本人の判断）。",
              "- 数ページだけ見ているので、緑区全体の全件ではない。", ""]
    return "\n".join(lines)


# ---------- 取得 ----------

def page_urls(spec: dict) -> list[str]:
    """設定の url と pagination（{page} を含む）から、見るページを max_pages まで並べる。"""
    urls: list[str] = []
    for u in spec.get("urls", []):
        urls.append(u if isinstance(u, str) else u["url"])
        tpl = None if isinstance(u, str) else u.get("page_url")
        for p in range(2, int(spec.get("max_pages", 1)) + 1):
            if tpl:
                urls.append(tpl.format(page=p))
    return urls


def fetch_sites(cfg: dict, sites: list[str]) -> list[SiteResult]:
    from playwright.sync_api import sync_playwright  # 取得の時だけ読み込む（テストでは不要）

    wait = max(3.0, float(cfg.get("wait_seconds", 5)))
    results: list[SiteResult] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=USER_AGENT, locale="ja-JP")
        page = ctx.new_page()
        for site in sites:
            spec = cfg["sites"].get(site) or {}
            res = SiteResult(site=site)
            results.append(res)
            if not spec.get("enabled", True):
                res.error = "設定で停止中"
                continue
            seen_urls: set[str] = set()
            for url in page_urls(spec):
                info: dict = {"url": url}
                try:
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    time.sleep(2)
                    info["status"] = resp.status if resp else None
                    if info["status"] and info["status"] >= 400:
                        res.pages.append(info)
                        res.error = f"HTTP {info['status']}"
                        time.sleep(wait)
                        break
                    content = page.content()
                    if is_challenge(page.title(), content):
                        info["challenge"] = True
                        res.pages.append(info)
                        res.error = "認証（ロボット確認）画面が出たため中止。回避はしない"
                        break
                    rows = PARSERS[site](content)
                    rows = [r for r in rows if not r.url or r.url not in seen_urls]
                    seen_urls.update(r.url for r in rows if r.url)
                    info["rows"] = len(rows)
                    res.pages.append(info)
                    res.listings.extend(rows)
                    if not rows:
                        if not res.listings:
                            res.error = "一覧を読めなかった（ページの形が変わった可能性）"
                        time.sleep(wait)
                        break
                except Exception as e:  # noqa: BLE001 — サイトごとに失敗を記録して次へ
                    info["error"] = f"{type(e).__name__}: {e}"[:200]
                    res.pages.append(info)
                    res.error = info["error"]
                    time.sleep(wait)
                    break
                time.sleep(wait)
        browser.close()
    return results


def write_csv(path: Path, ls: list[Listing]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for l in ls:
            w.writerow({k: v for k, v in asdict(l).items() if k in CSV_FIELDS})


def read_csv(path: Path) -> list[Listing]:
    out = []
    with path.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            out.append(Listing(
                site=r["site"], building=r["building"], address=r["address"], station=r["station"],
                age=r["age"], floor=r["floor"], rent=int(r["rent"]) if r["rent"] else None,
                admin_fee=int(r["admin_fee"]) if r["admin_fee"] else None, layout=r["layout"],
                area_m2=float(r["area_m2"]) if r["area_m2"] else None, url=r["url"],
                near=r["near"] == "True"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--sites", default="", help="カンマ区切り（既定は設定の全サイト）")
    ap.add_argument("--report-only", type=Path, help="保存済みの一覧 CSV から週報だけ作り直す")
    ap.add_argument("--today", help="日数計算の基準日（YYYY-MM-DD）")
    ap.add_argument("--notify", action="store_true", help="目安に当たり未通知なら #ai-hub に1行（同じ空室で1回）")
    ap.add_argument("--dry-run", action="store_true",
                    help="試し: 週報・状態を書かず、#ai-hub は jarvis_slack_webhook_post.py --dry-run で本文だけ表示")
    ap.add_argument("--fake-inquiries", help="試し用: 反響件数を Gmail を読まずに与える（数字 か unknown）")
    a = ap.parse_args(argv)

    cfg = json.loads(a.config.read_text(encoding="utf-8"))
    out_dir = a.config.parent
    now = datetime.now(JST)
    today = date.fromisoformat(a.today) if a.today else now.date()
    run_id = now.strftime("vrw-%Y%m%d-%H%M%S")
    flt = cfg["filter"]

    if a.report_only:
        p = a.report_only if a.report_only.is_absolute() else out_dir / a.report_only
        listings = read_csv(p)
        results = [SiteResult(site=s) for s in cfg["sites"]]
        own_found = []
    else:
        sites = [s for s in (a.sites.split(",") if a.sites else cfg["sites"].keys()) if s]
        results = fetch_sites(cfg, sites)
        listings = []
        for r in results:
            for l in r.listings:
                if matches(l, flt):
                    l.near = is_near(l, flt)
                    listings.append(l)
        write_csv(out_dir / "data" / f"{today.isoformat()}_listings.csv", listings)
        all_rows = [l for r in results for l in r.listings]
        own_found = [l for l in all_rows if is_own(l, flt)]
        write_csv(out_dir / "data" / f"{today.isoformat()}_raw.csv", all_rows)
        run = {"run_id": run_id, "at": now.isoformat(), "sites": [
            {"site": r.site, "pages": r.pages, "rows": len(r.listings),
             "matched": sum(1 for l in listings if l.site == r.site), "error": r.error,
             "status": site_status(r)[0]} for r in results]}
        (out_dir / "data" / f"{today.isoformat()}_run.json").write_text(
            json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")

    import vacancy_rent_alert as va  # 同じ scripts/ にある

    fetch = None
    if a.fake_inquiries is not None:
        def fetch(_q: str, _v: str = a.fake_inquiries) -> list[dict]:
            if _v == "unknown":
                raise RuntimeError("試し: 読めない")
            return [{"from": "test@example.invalid", "subject": "内見", "body": ""} for _ in range(int(_v))]
        for u in cfg.get("units") or []:  # 試しの件数がそのまま数えられるように
            u.setdefault("inquiry", {})["match_terms"] = []
        cfg.setdefault("inquiry_gmail", {}).update({"query": cfg.get("inquiry_gmail", {}).get("query") or "test",
                                                     "keywords": ["内見"], "exclude_from": []})
    uniq = dedup(listings)
    near = [l for l in uniq if l.near] or uniq
    recs = va.evaluate(cfg, today, [l.total for l in near if l.total], notify=a.notify,
                       dry_run=a.dry_run, fetch=fetch)
    report = build_report(cfg, results, listings, today, run_id, own_found, va.report_lines(cfg, recs))
    for r in recs:
        print(f"  alert {r['unit']}: {r['result']} {r['why']} notified={r['notified'] or '-'}")
        if r.get("line"):
            print(f"  line: {r['line']}")
    if a.dry_run:
        print(f"run_id={run_id} matched={len(listings)} report=(dry-run・書いていない)")
        return 0
    rp = out_dir / "週報" / f"{today.isoformat()}_週報_下書き.md"
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(report, encoding="utf-8")
    print(f"run_id={run_id} matched={len(listings)} report={rp}")
    for r in results:
        print(f"  {r.site}: pages={len(r.pages)} rows={len(r.listings)} error={r.error or '-'} status={site_status(r)[0]}")
    bad = incomplete_sites(results)
    if bad:
        # 全サイト0件でなくても警告する（週報の先頭にも同じ内容）。終了コードは 0 のまま（週報は書けている）
        print(f"WARN incomplete_sites={len(bad)}/{len(results)}: "
              + ", ".join(f"{r.site}={kind}" for r, kind, _ in bad))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""決算の採点表 v2（会社が公表した数字を、決めた線で機械的に点にする。売買の合図ではない）。

  python -m stock_fx_backtest.scorecard 入力.json            # 1社・1期分を採点して表示
  python -m stock_fx_backtest.scorecard 入力.json --prev 高い  # 前の期の区分を渡すと棚まで出す

v1（12点満点）から直した所（2026-12-13 Astra のレビュー2）:
1. 線の境界を排他にした（どの値も必ず 1 つの欄にだけ入る。例: 利益率 +0.3 ポイントは「ほぼ同じ」）。
2. 数字が取れない項目は 0 点にせず「保留」。保留が多い時は合計も棚も出さない。
3. 半期の累計か単四半期か、会社の予想か実績か、一時的な要因（事業の売却・前受金・為替など）を別の欄に残す。
4. 同じ業績の良さを何度も数えない。売上の伸び・利益率の変化・見通しの修正は「変化」の 1 組にまとめ、
   3 つの真ん中の点を 1 回だけ数える（0〜2点）。水準（ROE・現金・還元）は別に数える（0〜6点）。
5. 会社の型で当てはまらない項目は「対象外」にして、満点のほうを減らす（点ではなく得点率で比べる）。
   - 金融（銀行・保険）: 現金（FCF）は対象外。
   - 受注型（前受金の大きい製造業）: FCF は前受金（契約負債）の増えた分を引いた値で見る。引けない時は保留。
   - 配当を出していない会社: 還元は対象外。
   - 赤字の成長会社: 採点しない（現金が何年もつか、売上の伸びだけ記録する）。
6. 同業の真ん中との比べ（利益率・ROE）は札として残す。点には入れない。

線の数字は置いただけの案で、過去のデータで選び抜いた物ではない（過去の時点の決算の数字が無料で手に入らず、検証できていない）。
"""
from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path

COMPANY_TYPES = ("一般", "金融", "受注型", "赤字成長")
BASIS = ("単四半期", "累計", "通期")
KIND = ("実績", "会社予想")
PENDING = "保留"
NOT_APPLICABLE = "対象外"

# 線（案）。どれも「以上・未満」で排他。
SALES_HIGH = 10.0  # 売上の伸び %: 10 以上 → 2 / 0 以上 10 未満 → 1 / 0 未満 → 0
MARGIN_BAND = 0.5  # 利益率の変化（ポイント）: +0.5 以上 → 2 / -0.5 より上で +0.5 未満 → 1 / -0.5 以下 → 0
ROE_HIGH, ROE_LOW = 10.0, 8.0  # ROE %: 10 以上 → 2 / 8 以上 10 未満 → 1 / 8 未満 → 0
PAYOUT_GOOD, PAYOUT_MAX = 50.0, 80.0  # 配当性向 %: 80 超 → 0 / 増配かつ 50 以下 → 2 / ほかは 1
RATE_HIGH, RATE_MID = 0.75, 0.50  # 得点率: 0.75 以上 = 高い / 0.5 以上 0.75 未満 = 中 / 0.5 未満 = 低い
MIN_LEVEL_ITEMS = 2  # 水準の 3 項目のうち、点が付いた数がこれ未満なら全体を保留
MIN_CHANGE_ITEMS = 2  # 変化の 3 項目のうち、点が付いた数がこれ未満なら変化を保留


@dataclass
class Item:
    key: str
    label: str
    group: str  # 水準 / 変化
    points: float | None  # None = 点なし（保留か対象外）
    status: str  # 確定 / 保留 / 対象外
    reason: str
    basis: str = ""
    kind: str = ""
    one_off: str = ""
    page: str = ""


def _meta(m: dict | None) -> dict:
    m = m or {}
    return {"basis": m.get("basis", ""), "kind": m.get("kind", ""), "one_off": m.get("one_off", ""), "page": m.get("page", "")}


def _value(m: dict | None, key: str = "value"):
    if m is None:
        return None
    v = m.get(key)
    return None if v is None else float(v)


def score_sales(m: dict | None) -> Item:
    v = _value(m)
    if v is None:
        return Item("sales", "売上の伸び（前年の同じ期と比べて）", "変化", None, PENDING, "数字が取れていない", **_meta(m))
    p = 2 if v >= SALES_HIGH else 1 if v >= 0 else 0
    return Item("sales", "売上の伸び（前年の同じ期と比べて）", "変化", p, "確定", f"{v:+.1f}%", **_meta(m))


def score_margin_change(m: dict | None) -> Item:
    v = _value(m)
    if v is None:
        return Item("margin", "利益率の変化（前年の同じ期から）", "変化", None, PENDING, "数字が取れていない", **_meta(m))
    p = 2 if v >= MARGIN_BAND else 0 if v <= -MARGIN_BAND else 1
    return Item("margin", "利益率の変化（前年の同じ期から）", "変化", p, "確定", f"{v:+.2f}ポイント", **_meta(m))


def score_guidance(m: dict | None) -> Item:
    """value: '上方修正' / '据え置き' / '下方修正' / '非開示'（見通しを出さない会社）。"""
    v = None if m is None else m.get("value")
    table = {"上方修正": 2, "据え置き": 1, "下方修正": 0}
    if v == "非開示":
        return Item("guidance", "会社の通期の見通しの修正", "変化", None, NOT_APPLICABLE, "会社が見通しを出していない", **_meta(m))
    if v not in table:
        return Item("guidance", "会社の通期の見通しの修正", "変化", None, PENDING, "確認できていない", **_meta(m))
    return Item("guidance", "会社の通期の見通しの修正", "変化", table[v], "確定", str(v), **_meta(m))


def score_roe(m: dict | None) -> Item:
    v = _value(m)
    if v is None:
        return Item("roe", "ROE", "水準", None, PENDING, "数字が取れていない", **_meta(m))
    p = 2 if v >= ROE_HIGH else 1 if v >= ROE_LOW else 0
    return Item("roe", "ROE", "水準", p, "確定", f"{v:.1f}%", **_meta(m))


def score_fcf(m: dict | None, company_type: str) -> Item:
    """value=FCF、net_income=同じ期間の純利益、advances_change=前受金（契約負債）の増えた分（受注型で必須）。"""
    label = "現金（FCF = 営業CF＋投資CF）"
    if company_type == "金融":
        return Item("fcf", label, "水準", None, NOT_APPLICABLE, "金融は預金・保険の出入りで FCF の意味が違う", **_meta(m))
    v, ni = _value(m), _value(m, "net_income")
    if v is None or ni is None:
        return Item("fcf", label, "水準", None, PENDING, "FCF か純利益が取れていない", **_meta(m))
    note = ""
    if company_type == "受注型":
        adv = _value(m, "advances_change")
        if adv is None:
            return Item("fcf", label, "水準", None, PENDING, "前受金（契約負債）の増えた分が分からず、FCF をそのまま点にできない", **_meta(m))
        v = v - adv
        note = f"（前受金の増えた分 {adv:,.0f} を引いた後）"
    p = 2 if (v > 0 and v >= ni) else 1 if v > 0 else 0
    return Item("fcf", label, "水準", p, "確定", f"FCF {v:,.0f} / 純利益 {ni:,.0f}{note}", **_meta(m))


def score_dividend(m: dict | None) -> Item:
    """change: '増配' / '据え置き' / '減配' / '無配'。payout_pct = 年間の配当の予想 ÷ 会社予想の1株利益（同じ年度・同じ分母）。"""
    label = "還元（配当）"
    ch = None if m is None else m.get("change")
    if ch == "無配":
        return Item("dividend", label, "水準", None, NOT_APPLICABLE, "配当を出していない会社（方針の違いで、良し悪しではない）", **_meta(m))
    if ch == "減配":
        return Item("dividend", label, "水準", 0, "確定", "減配", **_meta(m))
    if ch not in ("増配", "据え置き"):
        return Item("dividend", label, "水準", None, PENDING, "増配・据え置き・減配が確認できていない", **_meta(m))
    pay = _value(m, "payout_pct")
    if pay is None:
        return Item("dividend", label, "水準", None, PENDING, "配当性向（予想の配当÷予想の1株利益）が取れていない", **_meta(m))
    if pay > PAYOUT_MAX:
        p = 0
    elif ch == "増配" and pay <= PAYOUT_GOOD:
        p = 2
    else:
        p = 1
    return Item("dividend", label, "水準", p, "確定", f"{ch}・配当性向 {pay:.1f}%", **_meta(m))


def peer_tag(value: float | None, peer_median: float | None, n_peers: int | None = None) -> str:
    """同業の真ん中との比べ（札。点には入れない）。"""
    if value is None or peer_median is None:
        return "同業との比べ: 不明"
    side = "上" if value > peer_median else "下" if value < peer_median else "同じ"
    n = f"・{n_peers}社" if n_peers else ""
    return f"同業の真ん中（{peer_median:g}{n}）より{side}"


def cheap_tag(per: float | None, market_per: float | None, pbr: float | None, dividend_yield: float | None, market_yield: float | None) -> str:
    """割安の札: PER が市場以下 / PBR 1.5 倍以下 / 利回りが市場の 1.5 倍以上 のうち 2 つ以上で「割安」。分かる数が 2 つ未満なら保留。"""
    checks: list[bool] = []
    if per is not None and market_per is not None and per > 0:
        checks.append(per <= market_per)
    if pbr is not None:
        checks.append(pbr <= 1.5)
    if dividend_yield is not None and market_yield is not None:
        checks.append(dividend_yield >= 1.5 * market_yield)
    if len(checks) < 2:
        return PENDING
    return "割安" if sum(checks) >= 2 else "割安でない"


@dataclass
class Card:
    symbol: str
    period: str
    company_type: str
    items: list[Item] = field(default_factory=list)
    level_points: float | None = None
    level_max: int = 0
    change_points: float | None = None
    total: float | None = None
    total_max: int = 0
    rate: float | None = None
    band: str = PENDING  # 高い / 中 / 低い / 保留 / 採点しない
    pending: list[str] = field(default_factory=list)
    dividend_cut: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "items"}
        d["items"] = [i.__dict__ for i in self.items]
        return d


def score_card(inp: dict) -> Card:
    ctype = inp.get("company_type", "一般")
    if ctype not in COMPANY_TYPES:
        raise ValueError(f"会社の型が分からない: {ctype}")
    card = Card(symbol=inp.get("symbol", ""), period=inp.get("period", ""), company_type=ctype)
    if ctype == "赤字成長":
        card.band = "採点しない"
        card.notes.append("赤字の成長会社は点を付けない。現金が何年もつか・売上の伸び・資金調達（株の数の増え方）だけ記録する。")
        return card
    items = [
        score_roe(inp.get("roe")),
        score_fcf(inp.get("fcf"), ctype),
        score_dividend(inp.get("dividend")),
        score_sales(inp.get("sales_yoy_pct")),
        score_margin_change(inp.get("margin_change_pt")),
        score_guidance(inp.get("guidance")),
    ]
    card.items = items
    card.pending = [i.label for i in items if i.status == PENDING]
    card.dividend_cut = any(i.key == "dividend" and i.reason == "減配" for i in items)
    for i in items:
        if i.basis == "累計" and i.group == "変化":
            card.notes.append(f"{i.label}: 累計の数字で見ている（単四半期が取れたら入れ替える）")
        if i.one_off:
            card.notes.append(f"{i.label}: 一時的な要因 → {i.one_off}")
        if i.key == "roe" and i.kind == "会社予想":
            card.notes.append("ROE: 会社の予想の値。実績が出たら入れ替える（予想と実績を混ぜて比べない）")
    level = [i for i in items if i.group == "水準"]
    change = [i for i in items if i.group == "変化"]
    lv_scored = [i for i in level if i.status == "確定"]
    lv_applicable = [i for i in level if i.status != NOT_APPLICABLE]
    ch_scored = [i for i in change if i.status == "確定"]
    # 水準: 当てはまる項目が全部そろった時だけ出す（保留を 0 点にしない）
    level_ok = len(lv_scored) == len(lv_applicable) and len(lv_scored) >= MIN_LEVEL_ITEMS
    if level_ok:
        card.level_points = float(sum(i.points for i in lv_scored))
        card.level_max = 2 * len(lv_scored)
    # 変化: 3 つを別々に足さず、真ん中の点を 1 回だけ数える
    change_ok = len(ch_scored) >= MIN_CHANGE_ITEMS
    if change_ok:
        card.change_points = float(statistics.median(i.points for i in ch_scored))
    if level_ok and change_ok:
        card.total = card.level_points + card.change_points
        card.total_max = card.level_max + 2
        card.rate = round(card.total / card.total_max, 3)
        card.band = "高い" if card.rate >= RATE_HIGH else "中" if card.rate >= RATE_MID else "低い"
    else:
        card.band = PENDING
    return card


def shelf(band: str, prev_bands: list[str], cheap: str, dividend_cut: bool = False, prev_shelf: str | None = None) -> str:
    """棚を決める。prev_bands は前の期までの区分（古い順。保留の期は入れない）。

    - 保留: 棚は前のまま動かさない（初回なら「保留」）。
    - A 買いの候補: 「高い」が 2 期続き、割安の札がある。
    - B 見張り: 「高い」だが、まだ 1 期目（初回を含む）か、割安でない・割安が保留。
    - C 様子見: 「中」。または「低い」の 1 期目。
    - D 外す: 「低い」が 2 期続く、または減配。
    """
    if band == "採点しない":
        return "点なし（現金と売上だけ記録）"
    if band == PENDING:
        return f"保留（{prev_shelf}のまま）" if prev_shelf else "保留"
    if dividend_cut:
        return "D 外す"
    last = prev_bands[-1] if prev_bands else None
    if band == "高い":
        if last == "高い" and cheap == "割安":
            return "A 買いの候補"
        if last is None:
            return "B 見張り（初回）"
        return "B 見張り"
    if band == "中":
        return "C 様子見"
    return "D 外す" if last == "低い" else "C 様子見（低いの1期目）"


def render(card: Card, shelf_name: str | None = None, tags: list[str] | None = None) -> str:
    lines = [f"{card.symbol} {card.period}（型: {card.company_type}）"]
    for i in card.items:
        pt = "—" if i.points is None else f"{i.points:g}"
        extra = " ".join(x for x in (i.basis, i.kind) if x)
        lines.append(f"  [{i.group}] {i.label}: {pt}点 {i.status}｜{i.reason}" + (f"｜{extra}" if extra else "") + (f"｜{i.page}" if i.page else ""))
    if card.total is not None:
        lines.append(f"  水準 {card.level_points:g}/{card.level_max}・変化 {card.change_points:g}/2 → 合計 {card.total:g}/{card.total_max}（得点率 {card.rate:.0%}・{card.band}）")
    else:
        lines.append(f"  合計は出さない（{card.band}）" + (f"｜保留: {'、'.join(card.pending)}" if card.pending else ""))
    for t in tags or []:
        lines.append(f"  札: {t}")
    for n in card.notes:
        lines.append(f"  注: {n}")
    if shelf_name:
        lines.append(f"  棚: {shelf_name}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="1社・1期分の入力（JSON）")
    ap.add_argument("--prev", action="append", default=[], help="前の期までの区分（高い/中/低い）。古い順に何回でも")
    ap.add_argument("--prev-shelf", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    inp = json.loads(Path(args.input).expanduser().read_text(encoding="utf-8"))
    card = score_card(inp)
    v = inp.get("valuation") or {}
    cheap = cheap_tag(v.get("per"), v.get("market_per"), v.get("pbr"), v.get("dividend_yield"), v.get("market_yield"))
    p = inp.get("peers") or {}
    tags = [f"割安の線: {cheap}"]
    if p:
        tags.append("利益率 " + peer_tag(p.get("margin"), p.get("margin_peer_median"), p.get("n")))
        tags.append("ROE " + peer_tag(p.get("roe"), p.get("roe_peer_median"), p.get("n")))
    sh = shelf(card.band, args.prev, cheap, card.dividend_cut, args.prev_shelf)
    if args.json:
        print(json.dumps({**card.to_dict(), "cheap": cheap, "tags": tags, "shelf": sh}, ensure_ascii=False, indent=1))
    else:
        print(render(card, sh, tags))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

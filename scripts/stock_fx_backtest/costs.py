"""売買コストの型（公式の料金表を写したもの。公開の料金表で、口座の情報ではない）。

- 立花証券 e支店（https://www.e-shiten.jp/TorihikiRule/cost/ ・2026-12-13 に読んだ。ページに改定日の記載なし）
  - 現物 個別手数料コース: 1注文の約定代金ごと（電子交付・税込）
  - 現物 定額手数料コース: 1日の現物約定代金の合計ごと。12万円まで無料
  注意: 「立花証券ストックハウス」（t-stockhouse.jp）は別のサービスで料金表が違う。取り違えない。
- FX: GMOクリック証券 FXネオ USD/JPY 0.2銭（9:00〜翌3:00・原則固定・例外あり）、それ以外の時間 3.8銭
  出所: https://www.click-sec.com/corp/guide/fxneo/commission_list/ （広告掲載日 2026/12/9）
"""
from __future__ import annotations

# (約定代金の上限, 手数料 円・税込)
ESHITEN_KOBETSU: list[tuple[float, float]] = [
    (100_000, 77),
    (200_000, 99),
    (500_000, 187),
    (1_000_000, 341),
    (1_500_000, 407),
    (3_000_000, 473),
    (6_000_000, 814),
    (10_000_000, 869),
    (float("inf"), 1_100),
]

# (1日の約定代金合計の上限, 手数料 円・税込)。1,000万円超は 100万円ごとに 253 円を足す
ESHITEN_TEIGAKU: list[tuple[float, float]] = [
    (120_000, 0),
    (200_000, 176),
    (500_000, 253),
    (1_000_000, 506),
    (2_000_000, 759),
    (3_000_000, 1_012),
    (4_000_000, 1_265),
    (5_000_000, 1_518),
    (6_000_000, 1_771),
    (7_000_000, 2_024),
    (8_000_000, 2_277),
    (9_000_000, 2_530),
    (10_000_000, 2_783),
]


def _lookup(table: list[tuple[float, float]], notional: float) -> float | None:
    for upper, fee in table:
        if notional <= upper:
            return float(fee)
    return None


def eshiten_kobetsu(notional: float) -> float:
    """個別コース: 1注文の約定代金 → 手数料（円）。"""
    if notional <= 0:
        return 0.0
    return float(_lookup(ESHITEN_KOBETSU, notional))


def eshiten_teigaku(day_total: float) -> float:
    """定額コース: 1日の約定代金の合計 → 手数料（円）。"""
    if day_total <= 0:
        return 0.0
    fee = _lookup(ESHITEN_TEIGAKU, day_total)
    if fee is not None:
        return fee
    extra_units = -(-(day_total - 10_000_000) // 1_000_000)  # 切り上げ
    return 2_783.0 + 253.0 * extra_units


def no_commission(notional: float) -> float:
    return 0.0


# FX（円/ドル）。スプレッドは往復で1回分。片道は半分。
FX_SPREAD_YEN_DAY = 0.002  # 0.2銭
FX_SPREAD_YEN_OFFHOURS = 0.038  # 3.8銭

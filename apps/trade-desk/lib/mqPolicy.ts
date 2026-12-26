/**
 * MQ会計評価 — 運用方針（顧客確定 2026-08-16・現金の範囲は 2026-12-27 に改定）
 *
 * 1. B/S初期: ローン残高トラッカーで他人資本を補正 + 税理士試算表等は手入力
 * 2. 現金: 事業の B/S に家計の現金は入れない。賃貸・AI・法人で分ける（2026-12-27 松野さん）。
 *    8/16 の「家計を含む」を上書きした。理由: 家計を含むと、給与や生活費で事業の自己資本が動く。
 *    マネジメントゲームの B/S も会社の現金だけを載せる。家計は /household-bs で見る。
 * 3. AI の Q: 案件数（補助KPI）
 */

export const MQ_POLICY = {
  cashIncludesHousehold: false,
  cashNote:
    "現金は事業の口座だけ（家計は入れない）。家計は家計B/Sで見ます。",
  amountUnit: "万円" as const,
  amountUnitNote: "円で計算し、画面だけ万円に四捨五入。",
  bsLoanSource: "loan_tracker" as const,
  bsManualOk: true,
  aiQUnit: "案件数" as const,
  realestateQUnit: "稼働戸月" as const,
  /** 先月まとめ促し: 翌月1〜10日（JST） */
  monthCloseWindowDays: [1, 10] as const,
  /**
   * 月次自動更新: 金曜の Zaim CSV 成功後に相乗り。
   * 毎月5日以降の当月初回。1月=前年+当年、2月=前年確定+当年、3〜12=当年。
   * source=manual は保護。確定年度は通常触らない（--reopen で再開）。
   */
  monthlyRefreshFromDay: 5,
} as const;

export function qUnitLabel(businessLine: string): string {
  if (businessLine === "ai") return MQ_POLICY.aiQUnit;
  return MQ_POLICY.realestateQUnit;
}

export function qFieldLabel(businessLine: string): string {
  return `Q（${qUnitLabel(businessLine)}）`;
}

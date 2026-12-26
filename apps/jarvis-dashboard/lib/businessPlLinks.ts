import { KURASHIFT_URL } from "./nav.ts";

export type BusinessPlLink = { label: string; url: string };

/**
 * 不動産と AI 事業の損益（PL）・貸借（BS）を見る KURASHIFT の画面。KPI 7枚目と /metrics から飛ぶ。
 * 貸借は不動産の年単位だけ。AI の資金繰り表は KURASHIFT 側が未対応なので載せない。
 */
export const BUSINESS_PL_LINKS: BusinessPlLink[] = [
  { label: "不動産：月の損益（暫定・利息と償却は未反映）", url: `${KURASHIFT_URL}/mq?grain=month&line=realestate` },
  { label: "不動産：資金繰り", url: `${KURASHIFT_URL}/mq?view=cashflow&line=realestate` },
  { label: "不動産：損益と貸借（年）", url: `${KURASHIFT_URL}/mq?view=re-pl` },
  { label: "AI事業：月の損益", url: `${KURASHIFT_URL}/mq?grain=month&line=ai` },
];

/** KURASHIFT の取込の記録（sync_meta のキー。月次更新の結果は Mac の scripts/jarvis_mq_monthly_refresh.py、明細を取り直した時刻 finance_at は scripts/jarvis_kurashift_history_ingest.py が書く） */
export const MQ_REFRESH_KEY = "mq_monthly_refresh";

/** リンクの横に出す「いつの値か」。明細を最後に取り直した日（日本時間）。finance_at が無い古い記録は、成功した月次更新の日。読めない・失敗の時は日付を作らない */
export function kurashiftAsOf(value: string | null | undefined): string {
  let day: string | null = null;
  try {
    const v = JSON.parse(value ?? "") as { at?: string; ok?: boolean; dry_run?: boolean; finance_at?: string } | null;
    const at = v?.finance_at ?? (v?.ok && !v.dry_run ? v.at : undefined);
    const t = at ? Date.parse(at) : NaN;
    if (Number.isFinite(t)) {
      const d = new Date(t + 9 * 3_600_000);
      day = `${d.getUTCMonth() + 1}月${d.getUTCDate()}日時点`;
    }
  } catch {
    // 下の「不明」を出す
  }
  return `KURASHIFT は月1回の取込・${day ?? "取込の日は不明"}`;
}

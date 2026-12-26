import { KURASHIFT_URL } from "./nav.ts";

export type BusinessPlLink = { label: string; url: string };

/**
 * 不動産と AI 事業の損益（PL）・貸借（BS）を見る KURASHIFT の画面。KPI 7枚目と /metrics から飛ぶ。
 * 貸借は不動産の年単位だけ。AI の資金繰り表は KURASHIFT 側が未対応なので載せない。
 */
export const BUSINESS_PL_LINKS: BusinessPlLink[] = [
  { label: "不動産：月の損益", url: `${KURASHIFT_URL}/mq?grain=month&line=realestate` },
  { label: "不動産：資金繰り", url: `${KURASHIFT_URL}/mq?view=cashflow&line=realestate` },
  { label: "不動産：損益と貸借（年）", url: `${KURASHIFT_URL}/mq?view=re-pl` },
  { label: "AI事業：月の損益", url: `${KURASHIFT_URL}/mq?grain=month&line=ai` },
];

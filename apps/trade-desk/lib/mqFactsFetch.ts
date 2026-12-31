/**
 * MQ period facts — PostgREST 1000件上限を超える全件取得
 */
import { fetchAllPages } from "./fetchAllPages";
import type { MqFactRow } from "./mqAggregate";
import { MQ_FACT_SELECT } from "./mqLeanSelect";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Sb = any;

/** /mq 画面用 — 年度スライサーが古い年まで届くよう全ページ取得 */
export async function fetchAllMqPeriodFacts(sb: Sb): Promise<MqFactRow[]> {
  return fetchAllPages((from, to) =>
    sb
      .from("kurashift_mq_period_facts")
      .select(MQ_FACT_SELECT)
      .order("period_month", { ascending: false })
      .order("business_line", { ascending: true })
      .order("entity", { ascending: true })
      .order("scenario_kind", { ascending: true })
      .order("plan_variant_id", { ascending: true })
      .range(from, to)
  );
}

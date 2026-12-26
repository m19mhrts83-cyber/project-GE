/**
 * 物件の判断ボタン（/deals）のサーバ側。Supabase を読む・書く（サーバ専用）。
 * 純粋な部品は lib/dealsCore.ts。
 */
import type { SupabaseClient } from "@supabase/supabase-js";
import type { Actor } from "@/lib/access";
import { writeDecision } from "@/lib/ownerDecisionLog";
import {
  buildDealCards,
  decisionFor,
  isMissingTable,
  type DealActBody,
  type DealCard,
  type DealRequestRow,
  type DealRow,
} from "@/lib/dealsCore";

const DEAL_COLS =
  "id, title, status, source, area, structure, price_man, yield_pct, match_score, inquiry_status, summary_json, first_seen_at, created_at, updated_at";

/** 一覧に出す新着の幅と件数 */
export const RECENT_DAYS = 14;
export const MAX_CARDS = 40;

export type LoadResult = { cards: DealCard[]; requestsReady: boolean; recentDays: number };

export async function loadDealCards(sb: SupabaseClient, now: Date = new Date()): Promise<LoadResult> {
  // 1) 依頼（直近30日）。表が無い＝migration 未適用でも物件は出す
  let requests: DealRequestRow[] = [];
  let requestsReady = true;
  const since30 = new Date(now.getTime() - 30 * 86400_000).toISOString();
  const rq = await sb
    .from("loopware_deal_requests")
    .select("id, deal_id, kind, status, requested_by, result, error_text, claimed_by, created_at, finished_at")
    .gte("created_at", since30)
    .order("created_at", { ascending: false })
    .limit(300);
  if (rq.error) {
    if (!isMissingTable(rq.error)) throw new Error(rq.error.message);
    requestsReady = false;
  } else {
    requests = (rq.data || []) as DealRequestRow[];
  }

  // 2) 未判断の新着（114 が残した info／viewing・問合せ前）
  const since = new Date(now.getTime() - RECENT_DAYS * 86400_000).toISOString();
  const dq = await sb
    .from("kurashift_re_deals")
    .select(DEAL_COLS)
    .in("status", ["info", "viewing"])
    .gte("first_seen_at", since)
    .or("inquiry_status.is.null,inquiry_status.in.(none,draft)")
    .order("match_score", { ascending: false, nullsFirst: false })
    .limit(MAX_CARDS);
  if (dq.error) throw new Error(dq.error.message);
  const deals = new Map<string, DealRow>();
  for (const d of (dq.data || []) as DealRow[]) deals.set(d.id, d);

  // 3) 依頼がある物件は新着の幅から外れても出す（結果を同じ物件で見るため）
  const extra = Array.from(new Set(requests.map((r) => r.deal_id))).filter((id) => !deals.has(id));
  for (let i = 0; i < extra.length; i += 100) {
    const r = await sb.from("kurashift_re_deals").select(DEAL_COLS).in("id", extra.slice(i, i + 100));
    if (r.error) throw new Error(r.error.message);
    for (const d of (r.data || []) as DealRow[]) deals.set(d.id, d);
  }

  return { cards: buildDealCards(Array.from(deals.values()), requests), requestsReady, recentDays: RECENT_DAYS };
}

export type ActResult =
  | {
      ok: true;
      decision: { persisted: boolean; id: number | null; duplicate: boolean; reason?: string };
      queued: { ok: boolean; id?: string; duplicate?: boolean; reason?: string } | null;
      passed?: boolean;
    }
  | { ok: false; status: number; error: string };

/**
 * ボタン1回分。順番: 物件を確かめる → 判断ログ → 依頼を積む（見送りは物件を passed に）。
 * 判断ログと依頼は別に成否を返す（保存できたかを画面で分けて見せる）。
 */
export async function actOnDeal(sb: SupabaseClient, v: DealActBody, actor: Actor, now: Date = new Date()): Promise<ActResult> {
  const got = await sb.from("kurashift_re_deals").select("id, title, status, inquiry_status, summary_json").eq("id", v.dealId).maybeSingle();
  if (got.error) return { ok: false, status: 500, error: got.error.message };
  const deal = got.data as (DealRow & { id: string }) | null;
  if (!deal) return { ok: false, status: 404, error: "deal_not_found" };
  if (deal.status === "passed" || deal.status === "archived") return { ok: false, status: 409, error: "already_passed" };

  const nowIso = now.toISOString();
  const d = await writeDecision(sb, decisionFor(v, deal, nowIso));
  if (!d.ok) return { ok: false, status: 400, error: d.error };
  const decision = d.persisted
    ? { persisted: true, id: d.id, duplicate: d.duplicate }
    : { persisted: false, id: null, duplicate: false, reason: d.reason };

  if (v.act === "pass") {
    // 114 の「見送り No」（mark_skip_no）と同じ形。問合せの状態には触れない
    const sj = { ...((deal.summary_json as Record<string, unknown>) || {}) };
    const prevGate = sj.property_gate && typeof sj.property_gate === "object" ? (sj.property_gate as Record<string, unknown>) : {};
    sj.property_gate = { ...prevGate, decision: "no", at: nowIso, source: `loopware_${actor}` };
    sj.auto_pass_reason = sj.auto_pass_reason || "property_gate_no";
    const up = await sb
      .from("kurashift_re_deals")
      .update({ status: "passed", summary_json: sj, updated_at: nowIso })
      .eq("id", deal.id)
      .in("status", ["info", "viewing", "offer", "loan"]);
    if (up.error) return { ok: false, status: 500, error: up.error.message };
    // 段階（依頼デッキ）: 見送り。失敗しても見送り自体は成功のまま（ログ1行）
    try {
      const st = await sb.from("kurashift_re_deals").select("stage").eq("id", deal.id).maybeSingle();
      const fromStage = (st.data as { stage?: string | null } | null)?.stage ?? null;
      if (!st.error && fromStage !== "passed") {
        const ev = await sb.from("kurashift_re_deal_stage_events").insert({
          deal_id: deal.id, from_stage: fromStage, to_stage: "passed", actor: `loopware:${actor}`, note: "button:pass",
        });
        if (ev.error) throw new Error(ev.error.message);
        await sb.from("kurashift_re_deals").update({ stage: "passed", stage_updated_at: nowIso }).eq("id", deal.id);
      }
    } catch (e) {
      console.warn(`deal stage soft-fail: ${e instanceof Error ? e.message : String(e)}`);
    }
    // 依頼中のものは取り消す（表が無ければ何もしない）
    const cx = await sb
      .from("loopware_deal_requests")
      .update({ status: "cancelled", finished_at: nowIso, updated_at: nowIso, error_text: "見送ったため取り消し" })
      .eq("deal_id", deal.id)
      .in("status", ["requested", "in_progress"]);
    if (cx.error && !isMissingTable(cx.error)) console.warn(`deal requests cancel soft-fail: ${cx.error.message}`);
    return { ok: true, decision, queued: null, passed: true };
  }

  const ins = await sb
    .from("loopware_deal_requests")
    .insert({
      deal_id: deal.id,
      kind: v.act,
      status: "requested",
      requested_by: actor,
      decision_idem_key: d.idemKey ?? v.idemKey,
      decision_id: d.persisted ? d.id : null,
      note: v.note,
    })
    .select("id")
    .single();
  if (ins.error) {
    if (ins.error.code === "23505") return { ok: true, decision, queued: { ok: true, duplicate: true } };
    if (isMissingTable(ins.error)) return { ok: true, decision, queued: { ok: false, reason: "requests_table_missing" } };
    return { ok: true, decision, queued: { ok: false, reason: ins.error.message } };
  }
  return { ok: true, decision, queued: { ok: true, id: String(ins.data?.id || "") } };
}

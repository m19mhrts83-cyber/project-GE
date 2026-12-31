import { createServiceClient } from "@/lib/supabase/admin";
import type { CommParty, PartySummary } from "@/lib/commHistory";
import {
  companyStatus,
  countStalls,
  jstDay,
  latestTodoistSnaps,
  matterView,
  unreadBelongs,
  type CompanyStatus,
  type MatterRow,
  type MatterView,
} from "@/lib/partnerMatters";

/**
 * パートナーの未返信と用件の読み出し（アイテム826）。/partners の一覧・詳細と /kpi の「パートナーの止まり」が同じ物を使う。
 * 読むだけ。読めなかった物は null / false で返し、0件と混ぜない。
 */
type Triage = { id: string; folder: string | null; partner: string | null };
type Party = Pick<CommParty, "party_id" | "name" | "partner_folder">;
export type PartnerBoard = {
  parties: Party[];
  /** null = 読めない */
  unread: Triage[] | null;
  matters: MatterView[];
  mattersOk: boolean;
  /** 見張りが最後に用件を見た時刻（無ければ未確認） */
  watchedAt: string | null;
};

const PAGE = 1000;

export async function loadPartnerBoard(now = Date.now()): Promise<PartnerBoard> {
  const empty: PartnerBoard = { parties: [], unread: null, matters: [], mattersOk: false, watchedAt: null };
  const sb = createServiceClient();
  if (!sb) return empty;
  const [partyRes, triageRes, matterRes, watchRes] = await Promise.all([
    sb.from("comm_parties").select("party_id,name,partner_folder").eq("active", true),
    sb.from("triage_items").select("id,folder,partner").eq("status", "pending").eq("lane", "partner").neq("kind", "activity").limit(PAGE),
    sb
      .from("comm_items")
      .select("id,party_id,occurred_at,work_status,due_on,payload")
      .not("payload->matter", "is", null)
      .order("occurred_at", { ascending: false })
      .limit(PAGE),
    sb
      .from("integrity_checks")
      .select("check_date,metrics,updated_at")
      .eq("check_group", "partners")
      .order("check_date", { ascending: false })
      .limit(200),
  ]);
  if (partyRes.error) return empty;
  const parties = (partyRes.data || []) as Party[];
  // 上限まで返ってきた時は数え切れていないので、読めた事にしない
  const unread = triageRes.error || (triageRes.data || []).length >= PAGE ? null : ((triageRes.data || []) as Triage[]);
  const rows = (matterRes.data || []) as MatterRow[];
  let mattersOk = !matterRes.error && rows.length < PAGE;
  const links = new Map<string, string[]>();
  if (mattersOk && rows.length) {
    const l = await sb.from("comm_links").select("item_id,target_id").eq("target_type", "todoist_task").in("item_id", rows.map((r) => r.id));
    if (l.error) mattersOk = false;
    for (const x of (l.data || []) as { item_id: string; target_id: string }[]) links.set(x.item_id, [...(links.get(x.item_id) ?? []), x.target_id]);
  }
  const watch = (watchRes.data || []) as { metrics: unknown; updated_at: string | null }[];
  const snaps = latestTodoistSnaps(watch);
  const today = jstDay(now);
  return {
    parties,
    unread,
    mattersOk,
    matters: mattersOk ? rows.map((r) => matterView(r, today, links.get(r.id) ?? [], snaps, now)) : [],
    watchedAt: watch.map((w) => w.updated_at).filter((v): v is string => !!v).sort().at(-1) ?? null,
  };
}

export function boardFor(b: PartnerBoard, name: string, lastExchangeAt: string): CompanyStatus {
  const same = b.parties.filter((p) => p.name === name);
  const ids = new Set(same.map((p) => p.party_id));
  return companyStatus({
    unread: b.unread ? b.unread.filter((t) => unreadBelongs(same, t)).length : null,
    mattersOk: b.mattersOk,
    matters: b.matters.filter((m) => m.partyId && ids.has(m.partyId)),
    lastExchangeAt,
  });
}

/** 一覧に出ない未返信・用件（台帳の直近に出てこない相手・名簿に結びつかない物）。黙って落とさないための数 */
export function offList(b: PartnerBoard, shown: PartySummary[]) {
  const names = new Set(shown.map((s) => s.name));
  const same = b.parties.filter((p) => names.has(p.name));
  const byName = Map.groupBy(same, (p) => p.name);
  const ids = new Set(same.map((p) => p.party_id));
  return {
    unread: (b.unread ?? []).filter((t) => ![...byName.values()].some((ps) => unreadBelongs(ps, t))).length,
    matters: b.matters.filter((m) => !m.partyId || !ids.has(m.partyId)),
  };
}

export const boardCounts = (b: PartnerBoard) => countStalls(b.matters);

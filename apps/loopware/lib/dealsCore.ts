/**
 * 物件の判断ボタン（/deals・アイテム307・2026-12-06）の純粋な部品。
 *
 * 物件ごとに3つ:
 *   inquiry_draft … 問い合わせ（資料請求）メールの下書きを頼む。送信はしない（送るのは既存の了承の流れ＝114 の Yes・KURASHIFT の送信）
 *   deep_research … 内見に行くか判断できるよう詳しい調査に回す。結果は同じ物件に戻る
 *   pass          … 見送る（114 の「見送り No」と同じ扱い：status=passed）
 *
 * 押したら (a) 判断ログ owner_decisions（surface=kurashift_deal・source=loopware）に1行、
 * (b) inquiry_draft／deep_research は loopware_deal_requests に依頼を1行積む。
 * 外部に依存しない（テストで直接読む）。
 */

export const DEAL_ACTS = ["inquiry_draft", "deep_research", "pass"] as const;
export type DealAct = (typeof DEAL_ACTS)[number];
export type RequestKind = Exclude<DealAct, "pass">;
export const REQUEST_KINDS: RequestKind[] = ["inquiry_draft", "deep_research"];

export const ACT_LABEL: Record<DealAct, string> = {
  inquiry_draft: "問い合わせメールを書く",
  deep_research: "詳しい調査に回す",
  pass: "見送る",
};

export type RequestStatus = "requested" | "in_progress" | "done" | "failed" | "cancelled";

export type DealRow = {
  id: string;
  title?: string | null;
  status?: string | null;
  source?: string | null;
  area?: string | null;
  structure?: string | null;
  price_man?: number | string | null;
  yield_pct?: number | string | null;
  match_score?: number | string | null;
  inquiry_status?: string | null;
  summary_json?: Record<string, unknown> | null;
  first_seen_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type DealRequestRow = {
  id: string;
  deal_id: string;
  kind: RequestKind;
  status: RequestStatus;
  requested_by?: string | null;
  result?: Record<string, unknown> | null;
  error_text?: string | null;
  claimed_by?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
};

/** 物件の画面に出す、依頼ごとの状態 */
export type RequestView = {
  kind: RequestKind;
  status: RequestStatus;
  label: string; // 依頼済み／作成中／下書きあり／調査中／結果あり／失敗
  tone: "wait" | "work" | "ready" | "fail";
  by: "owner" | "bot";
  at: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
};

export type DealCard = {
  id: string;
  title: string;
  status: string;
  area: string;
  priceMan: number | null;
  yieldPct: number | null;
  score: number | null;
  url: string;
  seenAt: string | null;
  inquiry: string; // inquiry_status（none／sending／awaiting_reply…）
  passed: boolean;
  requests: Partial<Record<RequestKind, RequestView>>;
};

const STATUS_LABEL: Record<RequestKind, Record<RequestStatus, string>> = {
  inquiry_draft: { requested: "依頼済み", in_progress: "作成中", done: "下書きあり", failed: "作れなかった", cancelled: "取り消し" },
  deep_research: { requested: "依頼済み", in_progress: "調査中", done: "結果あり", failed: "調べられなかった", cancelled: "取り消し" },
};

const STATUS_TONE: Record<RequestStatus, RequestView["tone"]> = {
  requested: "wait",
  in_progress: "work",
  done: "ready",
  failed: "fail",
  cancelled: "fail",
};

export function isDealAct(s: unknown): s is DealAct {
  return typeof s === "string" && (DEAL_ACTS as readonly string[]).includes(s);
}

export function isRequestKind(s: unknown): s is RequestKind {
  return typeof s === "string" && (REQUEST_KINDS as string[]).includes(s);
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function isDealId(s: unknown): s is string {
  return typeof s === "string" && UUID_RE.test(s);
}

export function requestView(r: DealRequestRow): RequestView {
  const kind = r.kind;
  const status = r.status;
  return {
    kind,
    status,
    label: STATUS_LABEL[kind]?.[status] ?? status,
    tone: STATUS_TONE[status] ?? "wait",
    by: r.requested_by === "bot" ? "bot" : "owner",
    at: r.finished_at || r.created_at || null,
    result: r.result && typeof r.result === "object" && Object.keys(r.result).length ? r.result : null,
    error: r.error_text ? String(r.error_text).slice(0, 300) : null,
  };
}

/** 同じ物件・同じ種類の依頼が複数あれば、「依頼中・作業中」→ 新しい順で1つに絞る */
export function latestRequests(rows: DealRequestRow[]): Map<string, Partial<Record<RequestKind, RequestView>>> {
  const rank = (r: DealRequestRow) => (r.status === "requested" || r.status === "in_progress" ? 1 : 0);
  const sorted = [...rows].sort((a, b) => {
    const d = rank(b) - rank(a);
    if (d) return d;
    return String(b.created_at || "").localeCompare(String(a.created_at || ""));
  });
  const out = new Map<string, Partial<Record<RequestKind, RequestView>>>();
  for (const r of sorted) {
    if (!isRequestKind(r.kind)) continue;
    const m = out.get(r.deal_id) || {};
    if (!m[r.kind]) m[r.kind] = requestView(r);
    out.set(r.deal_id, m);
  }
  return out;
}

function num(v: unknown): number | null {
  if (v === null || v === undefined || v === "") return null;
  const m = String(v).match(/-?\d[\d,]*(?:\.\d+)?/);
  if (!m) return null;
  const n = Number(m[0].replace(/,/g, ""));
  return Number.isFinite(n) ? n : null;
}

function pickText(sj: Record<string, unknown>, keys: string[]): string {
  const g = sj.grok && typeof sj.grok === "object" ? (sj.grok as Record<string, unknown>) : {};
  for (const k of keys) {
    const v = g[k] ?? sj[k];
    if (v !== undefined && v !== null && String(v).trim()) return String(v).trim();
  }
  return "";
}

/** 掲載URL（Google の転送URLは中身を取り出す）。http(s) 以外は空 */
export function listingUrl(sj: Record<string, unknown>): string {
  let s = pickText(sj, ["url", "listing_url", "inquiry_url"]).split("（")[0].split("(")[0].trim();
  try {
    const u = new URL(s);
    if ((u.hostname === "www.google.com" || u.hostname === "google.com") && u.pathname === "/url") {
      s = (u.searchParams.get("q") || u.searchParams.get("url") || "").trim();
    }
    const v = new URL(s);
    return v.protocol === "http:" || v.protocol === "https:" ? v.toString() : "";
  } catch {
    return "";
  }
}

/** 利回りを % に揃える。Grok 調査の行は 0.1469＝14.69% のように割合で入っていることがある（1 未満は割合とみなす） */
export function yieldPercent(v: number | null): number | null {
  if (v === null || v <= 0) return v;
  const pct = v < 1 ? v * 100 : v;
  return Math.round(pct * 100) / 100;
}

export function dealCard(d: DealRow, reqs?: Partial<Record<RequestKind, RequestView>>): DealCard {
  const sj = d.summary_json && typeof d.summary_json === "object" ? d.summary_json : {};
  const g = sj.grok && typeof sj.grok === "object" ? (sj.grok as Record<string, unknown>) : {};
  const area = pickText(sj, ["location"]) || String(d.area || "");
  return {
    id: d.id,
    title: String(d.title || "物件").slice(0, 120),
    status: String(d.status || ""),
    area: area.slice(0, 80),
    priceMan: num(d.price_man ?? g.price_man),
    yieldPct: yieldPercent(num(d.yield_pct ?? g.yield_pct)),
    score: num(d.match_score),
    url: listingUrl(sj),
    seenAt: d.first_seen_at || d.created_at || null,
    inquiry: String(d.inquiry_status || "none"),
    passed: d.status === "passed" || d.status === "archived",
    requests: reqs || {},
  };
}

/**
 * 画面に並べる順: 依頼の結果が出たもの → 依頼中 → 未判断（点数の高い順・新しい順）。
 * 見送ったもの（依頼が無い）は出さない。
 */
export function buildDealCards(deals: DealRow[], requests: DealRequestRow[]): DealCard[] {
  const byDeal = latestRequests(requests);
  const cards = deals.map((d) => dealCard(d, byDeal.get(d.id)));
  const group = (c: DealCard) => {
    const rs = Object.values(c.requests);
    if (rs.some((r) => r?.status === "done")) return 0;
    if (rs.some((r) => r?.status === "requested" || r?.status === "in_progress")) return 1;
    return 2;
  };
  return cards
    .filter((c) => !c.passed || Object.keys(c.requests).length > 0)
    .sort((a, b) => {
      const g = group(a) - group(b);
      if (g) return g;
      const s = (b.score ?? -1) - (a.score ?? -1);
      if (s) return s;
      return String(b.seenAt || "").localeCompare(String(a.seenAt || ""));
    });
}

/** その物件でまだ押せるボタン（依頼中・作業中の物は押せない。結果ありはやり直せる） */
export function availableActs(c: DealCard): DealAct[] {
  if (c.passed) return [];
  const busy = (k: RequestKind) => {
    const s = c.requests[k]?.status;
    return s === "requested" || s === "in_progress";
  };
  return DEAL_ACTS.filter((a) => a === "pass" || !busy(a));
}

export type DealActBody = {
  dealId: string;
  act: DealAct;
  idemKey: string;
  note: string | null;
  reasonTags: string[];
  shownAt: string | null;
};

/** POST /api/deals/act の中身を確かめる */
export function parseActBody(b: unknown): { ok: true; v: DealActBody } | { ok: false; error: string } {
  if (!b || typeof b !== "object") return { ok: false, error: "bad body" };
  const o = b as Record<string, unknown>;
  if (!isDealId(o.dealId)) return { ok: false, error: "dealId" };
  if (!isDealAct(o.act)) return { ok: false, error: "act" };
  const idemKey = String(o.idemKey || "").trim();
  if (idemKey.length < 8 || idemKey.length > 200) return { ok: false, error: "idemKey" };
  const note = String(o.note || "").trim().slice(0, 1000) || null;
  const reasonTags = Array.isArray(o.reasonTags) ? o.reasonTags.map((t) => String(t)).slice(0, 6) : [];
  const shownAt = typeof o.shownAt === "string" ? o.shownAt : null;
  return { ok: true, v: { dealId: o.dealId, act: o.act, idemKey, note, reasonTags, shownAt } };
}

/** 判断ログ（decisionContract の DecisionInput）の形 */
export function decisionFor(
  v: DealActBody,
  deal: Pick<DealRow, "id" | "title" | "status">,
  nowIso: string,
): {
  surface: "kurashift_deal";
  action: string;
  source: "loopware";
  targetType: "re_deal";
  targetId: string;
  employee: string;
  subject: string | null;
  note: string | null;
  idemKey: string;
  reasonTags: string[];
  timing: { shown_at?: string; decided_at: string };
  payload: Record<string, unknown>;
} {
  const action = v.act === "pass" ? "skipped" : v.act;
  return {
    surface: "kurashift_deal",
    action,
    source: "loopware",
    targetType: "re_deal",
    targetId: deal.id,
    // 依頼の受け手: 下書き=511 問合せ送信準備、調査=117 物件調査代行、見送り=114 一次判定
    employee: v.act === "inquiry_draft" ? "511" : v.act === "deep_research" ? "117" : "114",
    subject: deal.title ? String(deal.title).slice(0, 200) : null,
    note: v.note,
    idemKey: v.idemKey,
    reasonTags: v.reasonTags,
    timing: { ...(v.shownAt ? { shown_at: v.shownAt } : {}), decided_at: nowIso },
    payload: { deal_action: v.act, prev_status: deal.status || null, surface_detail: "loopware_deals" },
  };
}

/** Supabase の「表が無い」エラー（migration 未適用）か */
export function isMissingTable(err: { code?: string; message?: string } | null | undefined): boolean {
  if (!err) return false;
  return err.code === "42P01" || err.code === "PGRST205" || /does not exist|schema cache/i.test(String(err.message || ""));
}

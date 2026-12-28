/**
 * 物件の星取表（KURASHIFT /realestate/hoshitori・アイテム607／652）。判定の正本はここ1か所。
 * 物件の行を正本に、既にある記録（物件の行・判断履歴・仲介とのメール・融資の記録）から毎回組み立てる派生表示。
 * 表は持たない。ここは純関数だけ（読むのは hoshitoriLoad.ts、書くのは scripts/jarvis_hoshitori.py）。
 * Jarvis（ホームの大家業カード・旧 /hoshitori）は /api/re/summary をサーバー側で読むだけで、判定を持たない。
 *
 * 記号: ○証拠あり／△途中・返事待ち・一部不足／×見送り・不可／空＝未着手／？＝証拠不足・記録の食い違い。
 * 証拠の無いセルは○にしない。物件の行の status='viewing' は「見ている」の初期値なので内見とは数えない。
 * 資料請求の○は出来事（inquiry_sent など）と控え（送信の記録・フォーム送信の記録）だけで付ける。
 * 物件の行の列 inquiry_sent_at は Grok への依頼時刻が入っている行があるため根拠にしない（列だけなら要確認）。
 */

export type Mark = "ok" | "partial" | "ng" | "none" | "unknown";
export const MARK_CHAR: Record<Mark, string> = { ok: "○", partial: "△", ng: "×", none: "", unknown: "？" };

export const STEPS = [
  { key: "pick", label: "拾う", short: "拾う", folded: true },
  { key: "sieve", label: "一次ふるい", short: "ふるい", folded: true },
  { key: "inquiry", label: "資料請求", short: "資料請求", folded: false },
  { key: "reply", label: "返事・資料", short: "返事", folded: false },
  { key: "desk", label: "机上の確認", short: "机上", folded: false },
  { key: "consult", label: "運営へ購入相談", short: "運営相談", folded: false },
  { key: "answer", label: "運営の回答", short: "運営回答", folded: false },
  { key: "viewing", label: "内見", short: "内見", folded: false },
  { key: "repair", label: "修繕見積", short: "修繕", folded: false },
  { key: "offer", label: "指値・買付", short: "指値", folded: false },
  { key: "loan", label: "資金・融資", short: "融資", folded: false },
  { key: "close", label: "契約・決済", short: "決済", folded: false },
] as const;
export type StepKey = (typeof STEPS)[number]["key"];

/** 机上の確認の5項目。どれが○かの線は 004 ワムウの物件基準で、記録した人が付ける（画面は独自の条件を持たない）。 */
export const DESK_ITEMS = [
  { key: "land", label: "土地値" },
  { key: "hazard", label: "災害の区域" },
  { key: "rent", label: "家賃と利回り" },
  { key: "repair", label: "修繕の見込み" },
  { key: "road", label: "接道と再建築" },
] as const;

export const RECORD_OWNER = "ワムウ";
/** 「？」の期限（出てから何日） */
export const UNKNOWN_DAYS = 3;

export type DealRow = {
  id: string;
  title: string | null;
  status: string | null;
  stage: string | null;
  stage_updated_at: string | null;
  inquiry_status: string | null;
  inquiry_sent_at: string | null;
  owner_handed_on: string | null;
  price_man: number | null;
  area: string | null;
  property_fingerprint: string | null;
  summary_json: Record<string, unknown> | null;
  created_at: string | null;
  updated_at: string | null;
};
export type EventRow = {
  id: string;
  deal_id: string;
  event_type: string;
  actor: string | null;
  summary: string | null;
  payload: Record<string, unknown> | null;
  occurred_at: string;
};
export type MessageRow = {
  deal_id: string;
  direction: string;
  kind: string | null;
  occurred_at: string | null;
  subject: string | null;
};
export type LoanRow = {
  deal_id: string | null;
  status: string;
  consulted_on: string | null;
  updated_at: string | null;
  next_action: string | null;
  next_action_due: string | null;
  created_by: string | null;
};

export type HoshitoriInput = {
  deals: DealRow[];
  events: EventRow[];
  messages: MessageRow[];
  loans: LoanRow[];
  /** 愛知・岐阜・三重の市町村名（推奨エリアの判定） */
  cities: { pref_name: string; city_name: string }[];
};

export type Source = "メール" | "フォーム" | "物件の行" | "履歴" | "机上の確認" | "融資の記録" | "松野さんの言葉";
export type Evidence = {
  at: string | null;
  source: Source;
  by: string;
  label: string;
  /** 根拠の場所（URL）。無ければ KURASHIFT の物件ページ */
  href: string;
  /** Mac 上のファイル名など、リンクにできない根拠 */
  note?: string;
};
export type Unknown = { owner: string; since: string; due: string; overdue: boolean };
export type Cell = { mark: Mark; reason: string; evidence: Evidence[]; unknown?: Unknown };
export type NextAction = { text: string; owner: string; due: string | null };
export type Card = {
  id: string;
  memberIds: string[];
  title: string;
  priceMan: number | null;
  area: { label: string; rank: 1 | 2 | 3 | 0 };
  passed: boolean;
  cells: Record<StepKey, Cell>;
  /** いちばん先まで進んだ段 */
  current: StepKey;
  next: NextAction;
  /** 止まっている理由（先頭がいちばん大事） */
  stops: string[];
  /** 運営へ購入相談が空のまま内見・指値に進もうとしている */
  consultStop: boolean;
  lastAt: string | null;
  href: string;
};
export type Excluded = { id: string; title: string; reason: string };
export type Board = { active: Card[]; passed: Card[]; excluded: Excluded[]; overdue: { card: Card; step: StepKey; cell: Cell }[] };

const DEALS_UI = "https://jarvis-trade-desk.vercel.app/realestate/deals";
export const dealHref = (id: string) => `${DEALS_UI}?deal=${encodeURIComponent(id)}`;

const SENT_EVENTS = ["inquiry_sent", "inquiry_kamiooya_form", "inquiry_listing_web"];
/** 星取表の書き口（scripts/jarvis_hoshitori.py）が残す出来事。これがある物件は必ず載せる。 */
const PORT_EVENTS = ["unei_consult_sent", "unei_reply", "viewing_done", "offer_made", "owner_said"];
const PAST_DESK_STAGES = ["viewing", "offer", "loan", "closing"];

/** 配信メール由来の行（物件1件を指さない・自動で取り込んだだけ）。松野さんが「進める」とした物は残す。 */
const DISTRIBUTION = /新着|おすすめ物件|お問い合わせした物件に似た|新家便|物件\d+選|新規物件のご紹介|オレンジフォーム|\[Grok部長\]|物件リクエスト|メルマガ会員限定.*ご紹介/;

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const obj = (v: unknown): Record<string, unknown> =>
  v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
const sjOf = (d: DealRow) => obj(d.summary_json);
const action = (e: EventRow) => str(obj(e.payload).action);
const time = (iso: string | null | undefined) => {
  const t = iso ? Date.parse(iso) : NaN;
  return Number.isFinite(t) ? t : 0;
};
const newest = (list: (string | null | undefined)[]) =>
  list.reduce<string | null>((best, x) => (x && time(x) > time(best) ? x : best), null);
const oldest = (list: (string | null | undefined)[]) =>
  list.reduce<string | null>((best, x) => (x && (!best || time(x) < time(best)) ? x : best), null);
const jstDate = (iso: string) => new Date(time(iso) + 9 * 3600_000).toISOString().slice(0, 10);
export const mmdd = (iso: string | null) => {
  if (!iso) return "—";
  const [, m, d] = jstDate(iso).split("-");
  return `${Number(m)}/${Number(d)}`;
};
const daysSince = (iso: string, now: number) => Math.max(0, Math.floor((now - time(iso)) / 86_400_000));
const addDays = (iso: string, days: number) => jstDate(new Date(time(iso) + days * 86_400_000).toISOString());

/** 業者への資料請求ではなく、調査の依頼（Grok へ渡した）だけの行 */
const isHandoffOnly = (d: DealRow) =>
  d.inquiry_status === "awaiting_grok" || str(sjOf(d).inquiry_channel) === "grok_handoff";

/** 業者・運営へ資料請求を送った証拠 */
function sentEvidence(d: DealRow, events: EventRow[], messages: MessageRow[]): Evidence[] {
  const sj = sjOf(d);
  const href = dealHref(d.id);
  const out: Evidence[] = [];
  for (const e of events) {
    if (e.deal_id !== d.id || !SENT_EVENTS.includes(e.event_type)) continue;
    out.push({
      at: e.occurred_at,
      source: e.event_type === "inquiry_sent" ? "履歴" : "フォーム",
      by: e.actor || "—",
      label: e.summary || "資料請求を送った",
      href: str(obj(e.payload).url) || href,
      note: str(obj(e.payload).basis) || undefined,
    });
  }
  for (const m of messages) {
    if (m.deal_id !== d.id || m.direction !== "outbound" || m.kind !== "first_inquiry") continue;
    out.push({ at: m.occurred_at, source: "メール", by: "送信の記録", label: m.subject || "第一問合せ", href });
  }
  for (const [key, label] of [
    ["kamiooya_form_submitted_at", "神大家の物件紹介申込フォーム"],
    ["listing_web_submitted_at", "掲載ページの問合せフォーム"],
  ] as const) {
    if (str(sj[key])) {
      out.push({ at: str(sj[key]), source: "フォーム", by: str(sj[key.replace("_at", "_by")]) || "—", label, href });
    }
  }
  return out;
}

/** 列 inquiry_sent_at だけに送った日がある（出来事・控えが無い）。○の根拠にはしない。 */
const rowSentAt = (d: DealRow): string | null =>
  isHandoffOnly(d) ? null : d.inquiry_sent_at || str(sjOf(d).inquiry_sent_at) || null;

function replyEvidence(ids: Set<string>, events: EventRow[], messages: MessageRow[]): Evidence[] {
  const out: Evidence[] = [];
  for (const e of events) {
    if (!ids.has(e.deal_id) || e.event_type !== "inquiry_reply") continue;
    out.push({
      at: e.occurred_at,
      source: "メール",
      by: e.actor || "—",
      label: e.summary || "返事を受けた",
      href: str(obj(e.payload).url) || dealHref(e.deal_id),
      note: str(obj(e.payload).basis) || undefined,
    });
  }
  for (const m of messages) {
    if (!ids.has(m.deal_id) || m.direction !== "inbound") continue;
    out.push({ at: m.occurred_at, source: "メール", by: "受信の記録", label: m.subject || "返信", href: dealHref(m.deal_id) });
  }
  return out;
}

const fromEvent = (e: EventRow, source: Source, label?: string): Evidence => ({
  at: e.occurred_at,
  source,
  by: e.actor || "—",
  label: label || e.summary || e.event_type,
  href: str(obj(e.payload).url) || dealHref(e.deal_id),
  note: str(obj(e.payload).basis) || str(obj(e.payload).source_path) || undefined,
});

// ---------------------------------------------------------------- 同じ物件を1行に

/** 題名と価格から作る「同じ物件」の鍵。作れなければ null。 */
export function titleKey(d: Pick<DealRow, "title" | "price_man">): string | null {
  if (d.price_man == null) return null;
  let t = (d.title || "").trim().replace(/^((re|fwd?):\s*)+/i, "");
  t = t.replace(/^物件資料のご依頼（/, "").replace(/…?）$/, "");
  const grok = /^\[[^\]]*調査\]/.test(t);
  t = t.replace(/^\[[^\]]*\]/, "").replace(/[\s　]/g, "");
  if (grok) t = t.replace(/追記.*$/, "").replace(/（.*$/, "").replace(/\d+棟.*$/, "").replace(/\d+(\.\d+)?万.*$/, "");
  t = t.slice(0, 30);
  return t.length >= 6 ? `${t}|${d.price_man}` : null;
}

function groupDeals(deals: DealRow[]): DealRow[][] {
  const parent = new Map<string, string>(deals.map((d) => [d.id, d.id]));
  const find = (x: string): string => {
    let r = x;
    while (parent.get(r) !== r) r = parent.get(r)!;
    parent.set(x, r);
    return r;
  };
  const union = (a: string, b: string) => {
    if (parent.has(a) && parent.has(b)) parent.set(find(a), find(b));
  };
  const seen = new Map<string, string>();
  for (const d of deals) {
    const dup = str(sjOf(d).duplicate_of);
    if (dup) union(d.id, dup);
    const fp = d.property_fingerprint || "";
    for (const key of [fp.startsWith("url:") ? fp : null, titleKey(d)]) {
      if (!key) continue;
      const other = seen.get(key);
      if (other) union(d.id, other);
      else seen.set(key, d.id);
    }
  }
  const groups = new Map<string, DealRow[]>();
  for (const d of deals) {
    const root = find(d.id);
    groups.set(root, [...(groups.get(root) || []), d]);
  }
  return [...groups.values()];
}

export function displayTitle(title: string | null): string {
  return (title || "（題名なし）")
    .replace(/^\[[^\]]*調査\]\s*/, "")
    .replace(/^【神大家】物件紹介メール\s*/, "")
    .replace(/\s*追記 portal_sent$/, "")
    .replace(/^【要確認】お問い合わせ受付のお知らせ\//, "")
    .replace(/^(.{40}).+$/, "$1…");
}

export function areaOf(text: string, cities: HoshitoriInput["cities"]): Card["area"] {
  const hit =
    cities.find((c) => text.includes(c.pref_name)) || cities.find((c) => c.city_name && text.includes(c.city_name));
  if (hit) {
    return hit.pref_name === "愛知県" ? { label: "推奨（愛知）", rank: 1 } : { label: `次点（${hit.pref_name}）`, rank: 2 };
  }
  return /[都道府県市]/.test(text) ? { label: "エリア外", rank: 3 } : { label: "エリア未確認", rank: 0 };
}

// ---------------------------------------------------------------- 1物件の判定

const cell = (mark: Mark, reason: string, evidence: Evidence[] = []): Cell => ({ mark, reason, evidence });

function buildCard(members: DealRow[], input: HoshitoriInput, now: number): Card {
  const ids = new Set(members.map((d) => d.id));
  const events = input.events.filter((e) => ids.has(e.deal_id)).sort((a, b) => time(a.occurred_at) - time(b.occurred_at));
  const messages = input.messages.filter((m) => ids.has(m.deal_id));
  const loans = input.loans.filter((l) => l.deal_id && ids.has(l.deal_id));

  const evidenceCount = (d: DealRow) => events.filter((e) => e.deal_id === d.id && e.event_type !== "created").length;
  const rep = [...members].sort(
    (a, b) =>
      Number(a.status === "archived") - Number(b.status === "archived") ||
      evidenceCount(b) - evidenceCount(a) ||
      time(b.updated_at) - time(a.updated_at)
  )[0];
  const live = members.filter((d) => d.status !== "archived");
  const rows = live.length ? live : members;
  const href = dealHref(rep.id);
  const sj = sjOf(rep);
  const stage = rep.stage || "";
  const inquiryStatuses = new Set(rows.map((d) => d.inquiry_status || ""));
  const rowEvidence = (d: DealRow, label: string): Evidence => ({
    at: d.stage_updated_at || d.updated_at,
    source: "物件の行",
    by: "物件の行",
    label,
    href: dealHref(d.id),
  });

  const evOf = (type: string) => events.filter((e) => e.event_type === type);
  const notes = (act: string) => events.filter((e) => e.event_type === "note" && action(e) === act);

  // --- 資料請求・返事
  const sent = members.flatMap((d) => sentEvidence(d, events, messages));
  const replies = replyEvidence(ids, events, messages);
  const hasReplyRow = rows.find((d) => d.inquiry_status === "has_reply");
  const awaitingRow = rows.find((d) => d.inquiry_status === "awaiting_reply");

  // --- 運営
  const consultEv: Evidence[] = [
    ...evOf("unei_consult_sent").map((e) => fromEvent(e, "履歴")),
    ...evOf("ops_consult_form_submitted").map((e) => fromEvent(e, "フォーム")),
  ];
  if (!consultEv.length) {
    for (const d of members) {
      const at = str(sjOf(d).ops_consult_submitted_at);
      if (at) consultEv.push({ at, source: "フォーム", by: str(sjOf(d).ops_consult_submitted_by) || "—", label: "運営の購入相談フォーム", href });
    }
  }
  const answers = [...evOf("unei_reply"), ...notes("ops_consult_answered")];
  const answerEv: Evidence[] = answers.map((e) => fromEvent(e, "メール"));
  let verdict = answers.map((e) => str(obj(e.payload).verdict)).filter(Boolean).pop() || "";
  for (const d of members) {
    const s = sjOf(d);
    verdict = verdict || str(s.ops_consult_verdict);
    if (!answerEv.length && str(s.ops_consult_answered_at)) {
      answerEv.push({ at: str(s.ops_consult_answered_at), source: "物件の行", by: "物件の行", label: "運営の回答を反映", href });
    }
  }

  // --- 内見・指値・融資
  const viewed = evOf("viewing_done");
  const offers = evOf("offer_made");
  const viewingSj = obj(sj.viewing);
  const pastDesk = !!(viewed.length || offers.length || loans.length) || PAST_DESK_STAGES.includes(stage);

  const c = {} as Record<StepKey, Cell>;

  c.pick = cell("ok", "物件の行がある", [{ at: rep.created_at, source: "物件の行", by: "取込", label: "取り込んだ", href }]);

  const grok = obj(sj.grok);
  const listen = str(grok.listen_value);
  c.sieve = listen
    ? cell(listen === "聞く" ? "ok" : listen === "見送り" ? "ng" : "partial", `一次調査の判定: ${listen}`, [
        { at: rep.created_at, source: "物件の行", by: "一次調査", label: str(grok.reason_line) || `判定 ${listen}`, href },
      ])
    : cell("none", "ふるいの記録なし");

  if (sent.length) {
    c.inquiry = cell("ok", `${mmdd(oldest(sent.map((e) => e.at)))} に送った`, sent);
  } else if (hasReplyRow || replies.length) {
    c.inquiry = cell("unknown", "返事ありなのに、資料請求を送った日が空", [rowEvidence(hasReplyRow || rep, "返事ありの印")]);
  } else if (awaitingRow) {
    c.inquiry = cell("unknown", "返事待ちなのに、資料請求を送った日が空", [rowEvidence(awaitingRow, "返事待ちの印")]);
  } else if (rows.some(rowSentAt)) {
    const d = rows.find(rowSentAt)!;
    c.inquiry = cell("unknown", "送った日は物件の行の列にだけある（出来事・控えが無い）", [
      { at: rowSentAt(d), source: "物件の行", by: "物件の行", label: "列 inquiry_sent_at", href: dealHref(d.id) },
    ]);
  } else if (["sending", "draft", "awaiting_first_inquiry"].some((s) => inquiryStatuses.has(s))) {
    c.inquiry = cell("partial", "送る前（下書き・送信待ち）", [rowEvidence(rep, "問合せの状態")]);
  } else if (stage === "inquiry" || stage === "replied" || pastDesk) {
    c.inquiry = cell("unknown", "先へ進んでいるのに、送った記録が無い", [rowEvidence(rep, "段階")]);
  } else {
    c.inquiry = cell("none", "");
  }

  const replyPayloads = evOf("inquiry_reply").map((e) => obj(e.payload));
  const lastMissing = replyPayloads.length ? replyPayloads[replyPayloads.length - 1].missing : null;
  const missing = Array.isArray(lastMissing) ? lastMissing.map(String).filter(Boolean) : [];
  if (replies.length) {
    c.reply = missing.length
      ? cell("partial", `返事あり・不足: ${missing.join("、")}`, replies)
      : cell("ok", `${mmdd(newest(replies.map((e) => e.at)))} に返事`, replies);
  } else if (hasReplyRow) {
    c.reply = cell("unknown", "返事ありの印だけで、返事の記録が無い", [rowEvidence(hasReplyRow, "返事ありの印")]);
  } else if (awaitingRow || sent.length) {
    const from = newest(sent.map((e) => e.at));
    c.reply = cell("partial", from ? `返事待ち ${daysSince(from, now)}日` : "返事待ち", awaitingRow ? [rowEvidence(awaitingRow, "返事待ちの印")] : []);
  } else {
    c.reply = cell("none", "");
  }

  const checks = notes("desk_check");
  const lastCheck = checks[checks.length - 1];
  if (lastCheck) {
    const items = obj(obj(lastCheck.payload).items);
    const rowsOf = DESK_ITEMS.map((i) => {
      const v = obj(items[i.key]);
      return { label: i.label, state: str(v.state) || "unknown", note: str(v.note) };
    });
    const bad = rowsOf.filter((r) => r.state === "ng");
    const short = rowsOf.filter((r) => r.state !== "ok" && r.state !== "ng");
    const name = (r: { label: string; note: string }) => (r.note ? `${r.label}（${r.note}）` : r.label);
    const ev = [
      fromEvent(
        lastCheck,
        "机上の確認",
        rowsOf.map((r) => `${r.label} ${r.state === "ok" ? "○" : r.state === "ng" ? "×" : "△"}`).join(" ")
      ),
    ];
    c.desk = bad.length
      ? cell("ng", `不可: ${bad.map(name).join("、")}`, ev)
      : short.length
        ? cell("partial", `不足: ${short.map(name).join("、")}`, ev)
        : cell("ok", "5項目そろった", ev);
  } else if (notes("desk_check_done").length) {
    c.desk = cell("partial", "済んだ記録はあるが、5項目の記録が無い", notes("desk_check_done").map((e) => fromEvent(e, "机上の確認")));
  } else if (pastDesk) {
    c.desk = cell("unknown", "内見より先へ進んでいるのに、机上の確認の記録が無い", [rowEvidence(rep, "段階")]);
  } else {
    c.desk = cell("none", "");
  }

  const checkedNone = notes("unei_consult_checked_none");
  const lastNone = checkedNone[checkedNone.length - 1];
  if (consultEv.length) {
    c.consult = cell("ok", `${mmdd(newest(consultEv.map((e) => e.at)))} に送った`, consultEv);
  } else if (answerEv.length) {
    c.consult = cell("unknown", "回答の記録はあるのに、送った記録が無い", answerEv);
  } else if (lastNone) {
    c.consult = cell("none", `未相談（${mmdd(lastNone.occurred_at)} に確かめた）`, [fromEvent(lastNone, "履歴")]);
  } else if (pastDesk) {
    c.consult = cell("unknown", "机上の確認より先へ進んだのに、相談の記録が無い（一度確かめる）", [rowEvidence(rep, "段階")]);
  } else {
    c.consult = cell("none", "未相談（送った記録なし）");
  }

  if (answerEv.length) {
    c.answer = cell(verdict.includes("見送") ? "ng" : "ok", verdict || `${mmdd(newest(answerEv.map((e) => e.at)))} に回答`, answerEv);
  } else if (consultEv.length) {
    const from = newest(consultEv.map((e) => e.at));
    c.answer = cell("partial", from ? `回答待ち ${daysSince(from, now)}日` : "回答待ち");
  } else {
    c.answer = cell("none", "");
  }

  if (viewed.length) c.viewing = cell("ok", `${mmdd(newest(viewed.map((e) => e.occurred_at)))} に内見`, viewed.map((e) => fromEvent(e, "履歴")));
  else if (str(viewingSj.date)) c.viewing = cell("partial", `内見の予定 ${str(viewingSj.date)}`, [rowEvidence(rep, "内見の予定")]);
  else if (stage === "viewing") c.viewing = cell("unknown", "段階は内見なのに、実施の記録が無い", [rowEvidence(rep, "段階")]);
  else c.viewing = cell("none", "");

  const quotes = Array.isArray(viewingSj.repair_quotes) ? viewingSj.repair_quotes.length : 0;
  c.repair = quotes
    ? cell(quotes >= 2 ? "ok" : "partial", `見積 ${quotes}社${quotes >= 2 ? "" : "（2社以上で比べる）"}`, [rowEvidence(rep, "修繕見積")])
    : cell("none", "");

  if (offers.length) c.offer = cell("ok", `${mmdd(newest(offers.map((e) => e.occurred_at)))} に提示`, offers.map((e) => fromEvent(e, "履歴")));
  else if (stage === "offer") c.offer = cell("unknown", "段階は買付なのに、提示の記録が無い", [rowEvidence(rep, "段階")]);
  else c.offer = cell("none", "");

  const loan = [...loans].sort((a, b) => time(b.updated_at) - time(a.updated_at))[0];
  if (loan) {
    const mark: Mark = loan.status === "承認" ? "ok" : loan.status === "否決" || loan.status === "取下げ" ? "ng" : "partial";
    c.loan = cell(mark, loan.status, [
      { at: loan.updated_at, source: "融資の記録", by: loan.created_by || "—", label: loan.status, href },
    ]);
  } else if (stage === "loan") c.loan = cell("unknown", "段階は融資なのに、打診の記録が無い", [rowEvidence(rep, "段階")]);
  else c.loan = cell("none", "");

  c.close = stage === "closing" ? cell("partial", "決済の段階", [rowEvidence(rep, "段階")]) : cell("none", "");

  // --- 松野さんの一言で決まった事（段と記号を指定した物だけ。そのセルでいちばん新しい記録の時に効く）
  const said = evOf("owner_said");
  for (const e of said) {
    const p = obj(e.payload);
    const step = str(p.step) as StepKey;
    const mark = str(p.mark) as Mark;
    if (!c[step]) continue;
    const ev = fromEvent(e, "松野さんの言葉", str(p.words) || e.summary || "");
    const latest = time(e.occurred_at) >= time(newest(c[step].evidence.map((x) => x.at)));
    if (mark && mark in MARK_CHAR && latest) c[step] = cell(mark, str(p.words) || "松野さんの指示", [...c[step].evidence, ev]);
    else c[step] = { ...c[step], evidence: [...c[step].evidence, ev] };
  }

  // --- 見送り
  const passed = rep.status === "passed" || stage === "passed";
  const progressed = [...STEPS].reverse().find((s) => !s.folded && c[s.key].mark !== "none");
  const current: StepKey = progressed?.key || "pick";
  if (passed) {
    const at: StepKey = current === "pick" ? "inquiry" : current;
    c[at] = { ...c[at], mark: "ng", reason: c[at].reason ? `見送り（${c[at].reason}）` : "見送り", unknown: undefined };
  }

  // --- 「？」の担当と期限
  if (!passed) {
    for (const s of STEPS) {
      const x = c[s.key];
      if (x.mark !== "unknown") continue;
      const since = newest(x.evidence.map((e) => e.at)) || rep.updated_at || new Date(now).toISOString();
      const due = addDays(since, UNKNOWN_DAYS);
      c[s.key] = { ...x, unknown: { owner: RECORD_OWNER, since, due, overdue: jstDate(new Date(now).toISOString()) > due } };
    }
  }

  // --- 止まっている理由
  const towardViewing =
    c.desk.mark !== "none" ||
    c.viewing.mark !== "none" ||
    c.offer.mark !== "none" ||
    pastDesk ||
    said.some((e) => /内見|指値|買付/.test(str(obj(e.payload).next_action)));
  const consultStop = !passed && c.consult.mark !== "ok" && towardViewing;
  const stops: string[] = [];
  if (consultStop) stops.push("運営へ購入相談がまだ。内見・指値の前に相談する");
  if (!passed) {
    for (const s of STEPS) if (c[s.key].mark === "unknown") stops.push(`？${s.label}: ${c[s.key].reason}`);
    for (const k of ["desk", "reply", "answer", "inquiry", "loan"] as const) {
      const x = c[k];
      if (x.mark === "partial" || x.mark === "ng") stops.push(`${STEPS.find((s) => s.key === k)!.label}: ${x.reason}`);
    }
  }

  // --- 次の一手
  let next = nextAction(c, current);
  const directed = [...said].reverse().find((e) => str(obj(e.payload).next_action));
  if (directed) {
    const p = obj(directed.payload);
    next = { text: str(p.next_action), owner: str(p.owner) || RECORD_OWNER, due: str(p.due) || null };
  } else if (loan?.next_action && current === "loan") {
    next = { text: loan.next_action, owner: RECORD_OWNER, due: loan.next_action_due };
  }
  // 期限が決まっていない時、内見の予定が入っていればその日を期限にする（113 の Slack の親と同じ）
  const planned = str(viewingSj.date).slice(0, 10);
  if (!next.due && rep.status === "viewing" && !viewed.length && /^\d{4}-\d{2}-\d{2}$/.test(planned)) next = { ...next, due: planned };
  if (passed) next = { text: "見送り", owner: "—", due: null };

  const all = STEPS.filter((s) => s.key !== "pick" && s.key !== "sieve").flatMap((s) => c[s.key].evidence);
  const named = rows.find((d) => /^\[[^\]]*調査\]/.test(d.title || "") && !/追記/.test(d.title || "")) || rep;
  const text = [str(grok.location), str(obj(sj.s3_investigation).address), named.title || "", named.area || ""].join(" ");

  return {
    id: rep.id,
    memberIds: members.map((d) => d.id),
    title: displayTitle(named.title),
    priceMan: rep.price_man ?? members.find((d) => d.price_man != null)?.price_man ?? null,
    area: areaOf(text, input.cities),
    passed,
    cells: c,
    current,
    next,
    stops,
    consultStop,
    lastAt: newest(all.map((e) => e.at)),
    href,
  };
}

/** 「？」があれば確かめる。無ければ、いちばん先の段が△ならその続き、○なら次の段。 */
function nextAction(c: Record<StepKey, Cell>, current: StepKey): NextAction {
  const q = STEPS.find((s) => c[s.key].mark === "unknown");
  if (q) return { text: `${q.label}の記録を確かめる`, owner: c[q.key].unknown?.owner || RECORD_OWNER, due: c[q.key].unknown?.due || null };
  const order: StepKey[] = ["inquiry", "reply", "desk", "consult", "answer", "viewing", "offer", "loan", "close"];
  const at = order.indexOf(current === "repair" ? "viewing" : current);
  let key: StepKey = order[Math.max(0, at)];
  if (at >= 0 && c[key].mark === "ok") key = order[Math.min(order.length - 1, at + 1)];
  const text: Record<string, [string, string]> = {
    inquiry: ["資料請求を送る（了承を取ってから）", RECORD_OWNER],
    reply: [c.reply.reason.includes("不足") ? "足りない資料・答えを確かめる" : "返事を待つ（長ければ催促を考える）", RECORD_OWNER],
    desk: [c.desk.mark === "none" ? "机上の確認をする" : "机上の確認の不足を埋める", RECORD_OWNER],
    consult: ["運営へ購入相談を WeStudy から送る（松野さんの了承）", "ワムウ→松野さん"],
    answer: ["運営の回答を待つ", RECORD_OWNER],
    viewing: ["内見の日を決めて見に行く", "松野さん"],
    offer: ["指値・買付の案を出す", RECORD_OWNER],
    loan: ["資金・融資の手当てをする", RECORD_OWNER],
    close: ["契約・決済を進める", "松野さん"],
  };
  return { text: text[key][0], owner: text[key][1], due: null };
}

// ---------------------------------------------------------------- 全体

/** 載せるか。null=対象外（資料請求より前で、進めるとも言っていない）。 */
function scopeOf(members: DealRow[], input: HoshitoriInput): { include: boolean; reason: string } | null {
  const ids = new Set(members.map((d) => d.id));
  const events = input.events.filter((e) => ids.has(e.deal_id));
  const owner =
    members.some((d) => sjOf(d).pursue === true || !!d.owner_handed_on) ||
    events.some((e) => e.event_type === "note" && action(e) === "continue");
  const recorded =
    events.some((e) => PORT_EVENTS.includes(e.event_type) || e.event_type === "ops_consult_form_submitted") ||
    events.some((e) => action(e) === "desk_check") ||
    input.loans.some((l) => l.deal_id && ids.has(l.deal_id));
  const progressed =
    members.some((d) => sentEvidence(d, events, input.messages).length > 0) ||
    replyEvidence(ids, events, input.messages).length > 0 ||
    members.some((d) => d.status !== "archived" && ["awaiting_reply", "has_reply"].includes(d.inquiry_status || "")) ||
    members.some((d) => d.status !== "archived" && !!rowSentAt(d));
  if (!(owner || recorded || progressed)) return null;
  const distribution = members.every((d) => DISTRIBUTION.test(d.title || ""));
  if (distribution && !owner && !recorded) return { include: false, reason: "配信メール由来の行" };
  return { include: true, reason: "" };
}

export function buildBoard(input: HoshitoriInput, now: number = Date.now()): Board {
  const active: Card[] = [];
  const passed: Card[] = [];
  const excluded: Excluded[] = [];
  for (const members of groupDeals(input.deals)) {
    const scope = scopeOf(members, input);
    if (!scope) continue;
    if (!scope.include) {
      excluded.push({ id: members[0].id, title: displayTitle(members[0].title), reason: scope.reason });
      continue;
    }
    const card = buildCard(members, input, now);
    (card.passed ? passed : active).push(card);
  }
  const hasQ = (x: Card) => STEPS.some((s) => x.cells[s.key].mark === "unknown");
  const order = (a: Card, b: Card) =>
    Number(b.consultStop) - Number(a.consultStop) || Number(hasQ(b)) - Number(hasQ(a)) || time(b.lastAt) - time(a.lastAt);
  active.sort(order);
  passed.sort((a, b) => time(b.lastAt) - time(a.lastAt));
  const overdue = active.flatMap((card) =>
    STEPS.filter((s) => card.cells[s.key].unknown?.overdue).map((s) => ({ card, step: s.key, cell: card.cells[s.key] }))
  );
  overdue.sort((a, b) => time(b.cell.unknown!.since) - time(a.cell.unknown!.since));
  return { active, passed, excluded, overdue };
}

/** 1物件（同じ物件の行をまとめた組）の星取。載せる範囲の外でも作る（物件ページの1行用）。無ければ null。 */
export function cardFor(input: HoshitoriInput, dealId: string, now: number = Date.now()): Card | null {
  const members = groupDeals(input.deals).find((g) => g.some((d) => d.id === dealId));
  return members ? buildCard(members, input, now) : null;
}

/**
 * 物件の番号の一覧（読むだけ・ミッション013・アイテム861）。組み立てだけをここに置き、画面は app/property-numbers。
 * 番号の表（re_property_no_ledger ほか）は service_role だけが読める。画面はサーバーの鍵で読むだけで、書く所は持たない。
 */
export type NumberRow = { property_no: string; property_id: string; property_type: string | null; open_links: number | null };
export type LinkRow = { deal_id: string; property_id: string; link_kind: string };
export type HoldRow = { deal_id: string; reason: string; resend_hold: boolean };
export type DealRow = { id: string; title: string | null; status: string | null; stage: string | null };

export const HOLD_LABEL: Record<string, string> = {
  not_property: "物件でない",
  multi_property_mail: "1通に複数物件",
  missing_required: "必須の欄が空（県が読めない）",
  twin_unverified: "同じメールの裏付け待ち",
};
export const KIND_LABEL: Record<string, string> = { source: "元の行", duplicate_mail: "同じメールの写し", about: "物件についての話" };
export const STATUS_LABEL: Record<string, string> = { passed: "見送り", viewing: "候補・内見", info: "情報", archived: "保管" };
export const TYPE_LABEL: Record<string, string> = { kodate: "戸建", ap: "アパート", mansion_1: "マンション1棟", kubun: "区分", land: "土地", other: "その他" };

export type NumberGroup = { no: string; seq: number; type: string; deals: (DealRow & { kind: string })[] };
export type HoldGroup = DealRow & { reason: string; resend_hold: boolean };

const seqOf = (no: string) => Number(no.slice(3)) || 0;
const unknownDeal = (id: string): DealRow => ({ id, title: null, status: null, stage: null });

/** 番号ごとに、今つながっている行（閉じていない・試しでない物だけを渡す）をまとめる。番号の数字の順。 */
export function groupNumbers(nums: NumberRow[], links: LinkRow[], deals: DealRow[]): NumberGroup[] {
  const byDeal = new Map(deals.map((d) => [d.id, d]));
  const byProp = new Map<string, LinkRow[]>();
  for (const l of links) byProp.set(l.property_id, [...(byProp.get(l.property_id) || []), l]);
  return nums
    .map((n) => ({
      no: n.property_no,
      seq: seqOf(n.property_no),
      type: TYPE_LABEL[n.property_type || ""] || n.property_type || "—",
      deals: (byProp.get(n.property_id) || [])
        .map((l) => ({ ...(byDeal.get(l.deal_id) || unknownDeal(l.deal_id)), kind: KIND_LABEL[l.link_kind] || l.link_kind }))
        .sort((a, b) => (a.kind === "元の行" ? -1 : 0) - (b.kind === "元の行" ? -1 : 0) || String(a.title).localeCompare(String(b.title))),
    }))
    .sort((a, b) => a.seq - b.seq);
}

/** 番号を付けずに残した行（保留の印）。理由の順。 */
export function groupHolds(holds: HoldRow[], deals: DealRow[]): HoldGroup[] {
  const byDeal = new Map(deals.map((d) => [d.id, d]));
  const order = Object.keys(HOLD_LABEL);
  return holds
    .map((h) => ({ ...(byDeal.get(h.deal_id) || unknownDeal(h.deal_id)), reason: h.reason, resend_hold: h.resend_hold }))
    .sort((a, b) => order.indexOf(a.reason) - order.indexOf(b.reason) || String(a.title).localeCompare(String(b.title)));
}

/** ?q= の絞り込み。番号（KD-0076・kd76 など）か、行の題名の一部（No.336 など）。空なら全部。 */
export function matches(text: string | null, no: string, q: string): boolean {
  const s = q.trim().toLowerCase().replace(/\s+/g, "");
  if (!s) return true;
  const m = s.match(/^([a-z]{2})-?0*(\d+)$/);
  if (m && no) return no.toLowerCase().slice(0, 2) === m[1] && seqOf(no) === Number(m[2]);
  return (text || "").toLowerCase().replace(/\s+/g, "").includes(s) || no.toLowerCase().includes(s);
}

/** 表の行の番号（#）。表ごとに、見えている順に1から（絞り込んだ時はその中で1から）。物件の番号とは別の物。 */
export function rowNumbers<T>(rows: T[], start = 1): { n: number; row: T }[] {
  return rows.map((row, i) => ({ n: start + i, row }));
}

/**
 * 見出しの件数。total は元の表の件数（サーバーで数えた数）で、画面に出した行からは数えない。
 * 絞り込んだ時は「69 件中 3 件」。絞り込んでいないのに最後の番号と合わない時は、隠さずに「合いません」と出す。
 */
export function countLabel(shown: number, total: number | null, filtered: boolean): string {
  if (total == null) return `${shown} 件（全体の件数を読めませんでした）`;
  if (filtered) return `${total} 件中 ${shown} 件`;
  return shown === total ? `全 ${total} 件` : `全 ${total} 件（出せたのは ${shown} 件・合いません）`;
}

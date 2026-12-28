/**
 * 同じ物件の別案件が見送り・送信済みなら、Slack ゲートの Yes で送信ジョブを積む前に止める（2026-12-28）。
 *
 * 送信側（scripts/jarvis_kurashift_re_sibling_deals.py の sibling_send_block）と同じ考え方の写し。
 * 送信側が最後の関門で、ここは「送信中」にする前に止めて、理由を残すための前の関門。
 * - 見送り: 同じ物件（指紋が同じ、または同じ値段・地名で同じ業者）の別案件が passed → sibling_passed
 * - 送信済み: 同じ値段・地名で、同じ業者のドメインへ問合せを送った記録のある別案件 → sibling_sent
 * - 別案件が読めない → sibling_check_failed（送らない側に倒す）
 * 送る先はこの案件の contact_email → reply_to → from の最初に使えるドメイン。フリーメール・自分のドメインは使わない。
 * 自分たちの問合せ依頼の控え（件名 [KURASHIFT問合せ依頼]）の行は数えない。
 */

export type SiblingDeal = {
  id: string;
  title?: string | null;
  area?: string | null;
  price_man?: number | string | null;
  status?: string | null;
  inquiry_status?: string | null;
  property_fingerprint?: string | null;
  summary_json?: Record<string, unknown> | null;
};

export type SiblingMessage = {
  deal_id?: string | null;
  direction?: string | null;
  to_email?: string | null;
};

export type SiblingBlockReason = "sibling_passed" | "sibling_sent" | "sibling_check_failed";
export type SiblingBlock = { reason: SiblingBlockReason; sibling_id: string };

export const SIBLING_BLOCK_LABEL: Record<SiblingBlockReason, string> = {
  sibling_passed: "同じ物件の別の案件が見送り済み",
  sibling_sent: "同じ物件の別の案件で、同じ業者へ問合せ済み",
  sibling_check_failed: "同じ物件の別の案件を読めなかった",
};

/** scripts/jarvis_vendor_url_lib.py の SHARED_EMAIL_HOSTS と同じ（誰でも使えるメールのドメイン）。 */
const SHARED_EMAIL_HOSTS = [
  "gmail.com", "googlemail.com", "yahoo.co.jp", "ymail.ne.jp", "icloud.com", "me.com",
  "outlook.com", "outlook.jp", "hotmail.com", "hotmail.co.jp", "live.jp", "msn.com",
  "docomo.ne.jp", "ezweb.ne.jp", "au.com", "softbank.ne.jp", "i.softbank.jp", "nifty.com",
  "biglobe.ne.jp", "ocn.ne.jp", "so-net.ne.jp", "plala.or.jp", "aol.com", "commufa.jp",
  "ccnet.ne.jp", "starcat.ne.jp", "katch.ne.jp", "tees.ne.jp", "ctk.ne.jp", "gctv.ne.jp",
  "dreams.ne.jp", "asahi-net.or.jp", "dion.ne.jp", "zaq.ne.jp", "jcom.home.ne.jp", "jcom.zaq.ne.jp",
];
/** scripts/jarvis_kurashift_re_inquiry_channel.py の is_self_email と同じ会社ドメイン。 */
const SELF_HOSTS = ["livingsupport-matsu.co.jp"];
const OWN_COPY = /^\s*\[KURASHIFT問合せ依頼\]/;

const under = (host: string, bases: string[]) => bases.some((b) => host === b || host.endsWith(`.${b}`));

function sj(d: SiblingDeal): Record<string, unknown> {
  return d.summary_json && typeof d.summary_json === "object" ? d.summary_json : {};
}

/** メール欄（"名前 <a@b>"・カンマ区切り可）から業者のドメインだけ。 */
export function vendorHosts(...values: unknown[]): Set<string> {
  const out = new Set<string>();
  for (const v of values) {
    if (!v) continue;
    for (const m of String(v).matchAll(/[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})/g)) {
      let host = m[1].toLowerCase();
      if (host.startsWith("www.")) host = host.slice(4);
      if (under(host, SHARED_EMAIL_HOSTS) || under(host, SELF_HOSTS)) continue;
      out.add(host);
    }
  }
  return out;
}

export function outboundHostsByDeal(messages: SiblingMessage[]): Map<string, Set<string>> {
  const out = new Map<string, Set<string>>();
  for (const m of messages) {
    if (m.direction !== "outbound") continue;
    const id = String(m.deal_id || "");
    const hosts = vendorHosts(m.to_email);
    if (!id || !hosts.size) continue;
    const cur = out.get(id) || new Set<string>();
    hosts.forEach((h) => cur.add(h));
    out.set(id, cur);
  }
  return out;
}

const norm = (s: unknown) => String(s ?? "").normalize("NFKC").replace(/[\s　]+/g, "").toLowerCase();

/** scripts/jarvis_kurashift_re_deal_dedupe_merge.py の normalize_title と同じ接頭辞を外す。 */
export function normalizeTitle(title: unknown): string {
  let t = String(title ?? "").normalize("NFKC");
  t = t.replace(/^\s*(re|fw|fwd)\s*:\s*/i, "");
  t = t.replace(/\[(Grok調査|Grok部長|KURASHIFT問合せ依頼)\]\s*/gi, "");
  return norm(t);
}

export function priceKey(p: unknown): string {
  if (p === null || p === undefined || p === "") return "";
  const n = Number(p);
  return Number.isFinite(n) ? String(Math.round(n)) : "";
}

export function samePlace(a: SiblingDeal, b: SiblingDeal): boolean {
  const na = norm(a.area);
  const nb = norm(b.area);
  if (na && nb) return na === nb;
  if (na) return normalizeTitle(b.title).includes(na);
  if (nb) return normalizeTitle(a.title).includes(nb);
  return false;
}

export function samePricePlace(a: SiblingDeal, b: SiblingDeal): boolean {
  const pa = priceKey(a.price_man);
  return Boolean(pa) && pa === priceKey(b.price_man) && samePlace(a, b);
}

/** 保存済みの指紋（列 → summary_json）。無ければ空（送信側の算出は真似しない）。 */
export function storedFingerprint(d: SiblingDeal): string {
  const fp = String(d.property_fingerprint || sj(d).property_fingerprint || "").trim();
  return fp.startsWith("id:") ? "" : fp;
}

export function ownCopy(d: SiblingDeal): boolean {
  return OWN_COPY.test(String(d.title || "")) || [...vendorHostsRaw(sj(d).from)].some((h) => under(h, SELF_HOSTS));
}

function vendorHostsRaw(v: unknown): Set<string> {
  const out = new Set<string>();
  for (const m of String(v ?? "").matchAll(/@([A-Za-z0-9.-]+\.[A-Za-z]{2,})/g)) out.add(m[1].toLowerCase());
  return out;
}

const REPLY_SUBJECT = /^\s*(re|fw|fwd)\s*[:：]/i;

export function isReplyRow(d: SiblingDeal): boolean {
  return REPLY_SUBJECT.test(String(d.title || "")) || Boolean(sj(d).in_reply_to);
}

/** 送信側（resolve_agent_to）と同じ順で、送る先の業者ドメイン（contact_email → reply_to → from の最初に使える物）。 */
export function agentToHosts(d: SiblingDeal): Set<string> {
  const s = sj(d);
  for (const v of [s.contact_email, s.reply_to, s.from]) {
    const hosts = vendorHosts(v);
    if (hosts.size) return hosts;
  }
  return new Set<string>();
}

/**
 * Yes の前に止める理由。止めない時は null。
 * 「同じ業者」は、別案件で実際に送った宛先と、返信の形の別案件の差出だけで見る
 * （ポータルの新着メールの差出は、同じサイトから別の物件が何通も来るので業者とみなさない）。
 */
export function siblingSendBlock(
  deal: SiblingDeal,
  deals: SiblingDeal[],
  opts: { outbound?: Map<string, Set<string>>; toHosts?: Set<string> } = {},
): SiblingBlock | null {
  const me = String(deal.id || "");
  const to = opts.toHosts ?? agentToHosts(deal);
  const fp = storedFingerprint(deal);
  const meets = (hosts: Set<string>) => [...hosts].some((h) => to.has(h));
  for (const d of deals) {
    const did = String(d.id || "");
    if (!did || did === me || String(d.status || "") === "archived" || ownCopy(d)) continue;
    const sentHosts = opts.outbound?.get(did) || new Set<string>();
    const replyHosts = isReplyRow(d) ? vendorHosts(sj(d).from, sj(d).reply_to) : new Set<string>();
    const near = samePricePlace(deal, d);
    if (
      String(d.status || "") === "passed" &&
      ((fp && fp === storedFingerprint(d)) || (near && (meets(sentHosts) || meets(replyHosts))))
    ) {
      return { reason: "sibling_passed", sibling_id: did };
    }
    if (near && meets(sentHosts)) return { reason: "sibling_sent", sibling_id: did };
  }
  return null;
}

/** 保留リマインド・判断ページに出す1行。 */
export function sendBlockedLine(block: { reason?: unknown } | null | undefined): string {
  if (!block || typeof block !== "object") return "";
  const r = String(block.reason || "") as SiblingBlockReason;
  return `送れませんでした（${SIBLING_BLOCK_LABEL[r] || r || "理由不明"}）`;
}

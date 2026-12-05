/**
 * 融資の打診・調整の記録（kurashift_re_loan_consults）の型と入力チェック。
 * 安全境界: 記録と表示だけ。銀行・仲介への送信はしない。
 */

export const LOAN_SCHEMES = ["kodate_repair", "ap_purchase", "refinance", "other"] as const;
export const LOAN_SCHEME_LABEL: Record<(typeof LOAN_SCHEMES)[number], string> = {
  kodate_repair: "戸建の修繕",
  ap_purchase: "アパート購入",
  refinance: "借換え",
  other: "その他",
};
export const LOAN_PURPOSES = ["購入", "修繕", "諸費用", "借換え"] as const;
export const LOAN_CHANNELS = ["面談", "電話", "メール", "紹介者経由"] as const;
export const LOAN_STATUSES = ["打診中", "条件提示", "承認", "否決", "保留", "取下げ"] as const;

/** offered_terms_json のキーと画面の見出し */
export const OFFERED_TERM_FIELDS = [
  ["ltv", "LTV"],
  ["fee", "手数料"],
  ["life_insurance", "団信"],
  ["guarantor", "保証会社"],
  ["covenants", "特約"],
  ["collateral", "共担"],
] as const;

const TEXT_FIELDS = [
  "loan_id",
  "lender_id",
  "lender_branch",
  "via_person",
  "ask_notes",
  "reason",
  "next_action",
  "decision_id",
  "source_ref",
] as const;
const DATE_FIELDS = ["consulted_on", "response_on", "next_action_due"] as const;
const NUMBER_FIELDS = ["ask_amount_jpy", "ask_rate_pct", "offered_amount_jpy", "offered_rate_pct"] as const;
const INTEGER_FIELDS = ["ask_term_months", "offered_term_months"] as const;
const ENUM_FIELDS = {
  scheme: { values: LOAN_SCHEMES, nullable: false },
  purpose: { values: LOAN_PURPOSES, nullable: false },
  status: { values: LOAN_STATUSES, nullable: false },
  channel: { values: LOAN_CHANNELS, nullable: true },
} as const;

type TextField = (typeof TEXT_FIELDS)[number] | (typeof DATE_FIELDS)[number];
type NumberField = (typeof NUMBER_FIELDS)[number] | (typeof INTEGER_FIELDS)[number];

export type LoanConsult = { [K in TextField]: string | null } & {
  [K in NumberField]: number | null;
} & {
  id: string;
  deal_id: string | null;
  scheme: (typeof LOAN_SCHEMES)[number];
  purpose: (typeof LOAN_PURPOSES)[number];
  status: (typeof LOAN_STATUSES)[number];
  channel: (typeof LOAN_CHANNELS)[number] | null;
  offered_terms_json: Record<string, string>;
  created_by: string | null;
  created_at: string;
  updated_at: string;
};

function isRealDate(s: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const t = Date.parse(`${s}T00:00:00Z`);
  return !Number.isNaN(t) && new Date(t).toISOString().slice(0, 10) === s;
}

/**
 * 画面からの入力を列の値にする。送られてきた項目だけを返す（部分更新できる）。
 * id・deal_id・created_by などはここでは受け付けない。
 */
export function parseLoanConsultInput(
  body: unknown
): { ok: true; values: Record<string, unknown> } | { ok: false; error: string } {
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return { ok: false, error: "入力が不正です" };
  }
  const src = body as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  const blank = (v: unknown) => v == null || (typeof v === "string" && v.trim() === "");

  for (const f of TEXT_FIELDS) {
    if (src[f] === undefined) continue;
    out[f] = blank(src[f]) ? null : String(src[f]).trim();
  }
  for (const f of DATE_FIELDS) {
    if (src[f] === undefined) continue;
    if (blank(src[f])) out[f] = null;
    else if (isRealDate(String(src[f]))) out[f] = String(src[f]);
    else return { ok: false, error: `${f} は YYYY-MM-DD` };
  }
  for (const f of [...NUMBER_FIELDS, ...INTEGER_FIELDS]) {
    if (src[f] === undefined) continue;
    if (blank(src[f])) {
      out[f] = null;
      continue;
    }
    const n = Number(src[f]);
    const integer = (INTEGER_FIELDS as readonly string[]).includes(f);
    if (!Number.isFinite(n) || n < 0 || (integer && !Number.isInteger(n))) {
      return { ok: false, error: `${f} が不正な数値です` };
    }
    out[f] = n;
  }
  for (const [f, rule] of Object.entries(ENUM_FIELDS)) {
    if (src[f] === undefined) continue;
    if (rule.nullable && blank(src[f])) out[f] = null;
    else if ((rule.values as readonly unknown[]).includes(src[f])) out[f] = src[f];
    else return { ok: false, error: `${f} が不正です` };
  }
  if (src.offered_terms_json !== undefined) {
    const t = src.offered_terms_json;
    if (!t || typeof t !== "object" || Array.isArray(t)) {
      return { ok: false, error: "offered_terms_json が不正です" };
    }
    out.offered_terms_json = Object.fromEntries(
      Object.entries(t as Record<string, unknown>)
        .filter(([, v]) => !blank(v))
        .map(([k, v]) => [k, String(v).trim()])
    );
  }
  return { ok: true, values: out };
}

/** 次の一手の期限が過ぎているか（取下げは除く） */
export function isNextActionOverdue(
  c: Pick<LoanConsult, "status" | "next_action_due">,
  today: string
): boolean {
  return c.status !== "取下げ" && Boolean(c.next_action_due) && String(c.next_action_due) < today;
}

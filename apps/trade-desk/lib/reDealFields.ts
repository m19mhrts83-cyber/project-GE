/**
 * 戸建ての工程一覧（アイテム612）— kurashift_re_deal_field_values の field_id と表示名。
 *
 * 正本の一覧: config/kurashift_re_research_fields.yaml（group: A〜D の行）。
 * この表と YAML のずれは lib/reDealFields.selftest.ts で止める。
 *
 * 未確認の項目: その field_id の行の value_text を空のまま、check_owner（担当）と
 * check_due（次に確かめる日）を入れる。確かめ終えたら status=verified・verified_at を入れ、
 * check_owner と check_due は消さずに残す（誰がいつ確かめる予定だったかの記録）。
 */

export type FieldGroup = "A" | "B" | "C" | "D";
export type FieldValueType = "text" | "number" | "date";

export type PipelineField = {
  id: string;
  label: string;
  group: FieldGroup;
  valueType: FieldValueType;
  /** ⑥前に物件の画面で見る4つ（家賃の根拠・指値・修繕・15%検算） */
  preOffer?: boolean;
  /** 入れ方の注意（画面の小さい字） */
  hint?: string;
  /** 諸費用の内訳（足すと closing_costs_man） */
  closingCostPart?: boolean;
};

export const FIELD_GROUP_LABEL: Record<FieldGroup, string> = {
  A: "⑥前に見る4つ",
  B: "⑥前の点検",
  C: "⑨期限・契約",
  D: "採るか見送るか",
};

export const PIPELINE_FIELDS: PipelineField[] = [
  // A. ⑥前に見る4つ
  { id: "rent_basis_man", label: "保守家賃（月額・万円）", group: "A", valueType: "number", preOffer: true, hint: "根拠（類似募集の件数・URL）は根拠の欄へ" },
  { id: "offer_plan_man", label: "指値の案（万円）", group: "A", valueType: "number", preOffer: true },
  { id: "offer_cap_man", label: "指値の上限（万円）", group: "A", valueType: "number", preOffer: true, hint: "保守家賃×12÷0.15−修繕実費−諸費用" },
  { id: "repair_quote_nego_man", label: "修繕の交渉額（万円）", group: "A", valueType: "number", preOffer: true, hint: "交渉に使う額" },
  { id: "repair_cost_real_man", label: "修繕の実費見込み（万円）", group: "A", valueType: "number", preOffer: true },
  { id: "yield_after_repair_pct", label: "修繕後利回り（%）", group: "A", valueType: "number", preOffer: true, hint: "15%の検算" },
  // 諸費用（指値の上限と15%検算に入れる）。内訳があれば内訳の合計、無ければ合計を手で
  { id: "closing_costs_man", label: "諸費用の合計（万円）", group: "A", valueType: "number", hint: "内訳があれば内訳を足した値を使う" },
  { id: "closing_cost_registration_man", label: "諸費用: 登記・司法書士（万円）", group: "A", valueType: "number", closingCostPart: true },
  { id: "closing_cost_brokerage_man", label: "諸費用: 仲介手数料（万円）", group: "A", valueType: "number", closingCostPart: true },
  { id: "closing_cost_acquisition_tax_man", label: "諸費用: 不動産取得税（万円）", group: "A", valueType: "number", closingCostPart: true },
  { id: "closing_cost_property_tax_man", label: "諸費用: 固定資産税の精算（万円）", group: "A", valueType: "number", closingCostPart: true },
  { id: "closing_cost_fire_insurance_man", label: "諸費用: 火災保険（万円）", group: "A", valueType: "number", closingCostPart: true },
  { id: "closing_cost_disposal_man", label: "諸費用: 残置物の処分（万円）", group: "A", valueType: "number", closingCostPart: true },

  // B. ⑥前の点検
  { id: "land_value_ratio_pct", label: "土地値の割合（%）", group: "B", valueType: "number", hint: "路線価/評価額から" },
  { id: "sewer", label: "下水（公共・浄化槽・汲み取り）", group: "B", valueType: "text" },
  { id: "road_access", label: "接道", group: "B", valueType: "text" },
  { id: "buyer_entity", label: "買う名義（個人・法人）", group: "B", valueType: "text" },
  { id: "funds_purchase_ok", label: "購入の資金（足りるか）", group: "B", valueType: "text" },
  { id: "funds_repair_ok", label: "修繕の資金（足りるか）", group: "B", valueType: "text" },
  { id: "exit_plan", label: "出口の案", group: "B", valueType: "text" },
  { id: "skip_reason", label: "見送るならその理由", group: "B", valueType: "text" },

  // C. ⑨期限・契約
  { id: "deposit_release_terms", label: "手付解除の条文（文言そのまま）", group: "C", valueType: "text", hint: "日付に直さない" },
  { id: "deposit_release_checked_on", label: "手付解除を社内で確かめた日", group: "C", valueType: "date" },
  { id: "loan_use", label: "融資を使うか（使う・使わない＝現金）", group: "C", valueType: "text", hint: "使う・使わない" },
  { id: "loan_clause_lender", label: "ローン特約: 金融機関", group: "C", valueType: "text" },
  { id: "loan_clause_amount_man", label: "ローン特約: 金額（万円）", group: "C", valueType: "number" },
  { id: "loan_approval_deadline", label: "ローン特約: 融資承認の期限", group: "C", valueType: "date" },
  { id: "loan_cancel_notice_deadline", label: "ローン特約: 白紙解除を知らせる期限", group: "C", valueType: "date" },
  { id: "extension_memo", label: "覚書（有無と新しい期限）", group: "C", valueType: "text" },
  { id: "settlement_date", label: "決済日", group: "C", valueType: "date" },
  { id: "deposit_man", label: "手付金（万円）", group: "C", valueType: "number" },
  { id: "penalty_pct", label: "違約金（%）", group: "C", valueType: "number" },
  { id: "seller_type", label: "売主（業者・個人）", group: "C", valueType: "text" },
  { id: "nonconformity_liability", label: "契約不適合責任（免除・○か月）", group: "C", valueType: "text", hint: "業者売主で2年未満・免除なら要注意" },
  { id: "scrivener", label: "司法書士（自分で手配か・見積）", group: "C", valueType: "text" },
  { id: "acquisition_tax_notice", label: "不動産取得税の通知", group: "C", valueType: "text", hint: "決済の半年後ほど" },
  { id: "property_tax_proration", label: "固定資産税の精算", group: "C", valueType: "text" },
  { id: "fire_insurance_start", label: "火災保険の開始", group: "C", valueType: "text" },
  { id: "acquired_on", label: "取得日", group: "C", valueType: "date" },
  { id: "first_long_term_sale_year", label: "長期譲渡になる最初の年（個人）", group: "C", valueType: "number", hint: "売った年の1/1時点で5年超" },

  // D. 採るか見送るか
  { id: "go_nogo", label: "採るか見送るか", group: "D", valueType: "text", hint: "採る・見送る" },
  { id: "go_nogo_reason", label: "採る・見送るの理由", group: "D", valueType: "text" },
];

const BY_ID = new Map(PIPELINE_FIELDS.map((f) => [f.id, f]));

export function pipelineField(id: string): PipelineField | undefined {
  return BY_ID.get(id);
}

/** 表示名。一覧に無い field_id はそのまま返す */
export function fieldLabel(id: string): string {
  return BY_ID.get(id)?.label ?? id;
}

/** ローン特約の4つ。どれかが空なら🔴 */
export const LOAN_CLAUSE_FIELDS = [
  "loan_clause_lender",
  "loan_clause_amount_man",
  "loan_approval_deadline",
  "loan_cancel_notice_deadline",
] as const;

export const PRE_OFFER_FIELDS = PIPELINE_FIELDS.filter((f) => f.preOffer).map((f) => f.id);

/** DB の行（読むのに使う列だけ） */
export type FieldValueRow = {
  field_id: string;
  value_text: string | null;
  value_number: number | string | null;
  source_type?: string | null;
  source_ref?: string | null;
  source_excerpt?: string | null;
  status?: string | null;
  verified_at?: string | null;
  check_owner?: string | null;
  check_due?: string | null;
};

export function hasValue(r: FieldValueRow | undefined): boolean {
  if (!r) return false;
  if (r.value_number != null && r.value_number !== "") return true;
  return Boolean(r.value_text && r.value_text.trim());
}

export function numberOf(r: FieldValueRow | undefined): number | null {
  if (!r) return null;
  const raw = r.value_number ?? r.value_text;
  if (raw == null) return null;
  const t = String(raw).replace(/,/g, "").trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

/** 確認待ち: まだ確かめ終えておらず、担当か次の日が入っている */
export function isCheckPending(r: FieldValueRow): boolean {
  if (r.verified_at || r.status === "verified") return false;
  return Boolean((r.check_owner && r.check_owner.trim()) || r.check_due);
}

/** 確認待ちだけを check_due の近い順に（日なしは最後、同じ日は一覧の順） */
export function pendingChecksByDue(rows: FieldValueRow[]): FieldValueRow[] {
  const order = (id: string) => {
    const i = PIPELINE_FIELDS.findIndex((f) => f.id === id);
    return i < 0 ? PIPELINE_FIELDS.length : i;
  };
  return rows
    .filter(isCheckPending)
    .slice()
    .sort((a, b) => {
      const da = a.check_due || "";
      const db = b.check_due || "";
      if (da !== db) {
        if (!da) return 1;
        if (!db) return -1;
        return da < db ? -1 : 1;
      }
      return order(a.field_id) - order(b.field_id);
    });
}

/** ローン特約の4つのうち空のもの（全部入っていれば空配列） */
export function missingLoanClause(rows: FieldValueRow[]): string[] {
  const m = new Map(rows.map((r) => [r.field_id, r]));
  return LOAN_CLAUSE_FIELDS.filter((id) => !hasValue(m.get(id)));
}

export type LoanClauseState =
  /** 4つともそろっている */
  | { kind: "complete" }
  /** 融資を使わない（現金）と入っていて、4つとも空 */
  | { kind: "cash" }
  /** 4つとも空で、融資を使うかも未確認 */
  | { kind: "unknown" }
  /** 融資を使う・または1つ以上入っているのに空がある → 🔴 */
  | { kind: "missing"; missing: string[] };

function loanUseOf(r: FieldValueRow | undefined): "use" | "cash" | null {
  const t = (r?.value_text || "").trim();
  if (!t) return null;
  if (/使わない|現金|なし|無し/.test(t)) return "cash";
  if (/使う|あり|有り|利用/.test(t)) return "use";
  return null;
}

/** ローン特約の表示の分け方。4つとも空なら🔴にせず、現金か未確認かを出す */
export function loanClauseState(rows: FieldValueRow[]): LoanClauseState {
  const missing = missingLoanClause(rows);
  if (missing.length === 0) return { kind: "complete" };
  const use = loanUseOf(rows.find((r) => r.field_id === "loan_use"));
  if (missing.length === LOAN_CLAUSE_FIELDS.length && use !== "use") {
    return { kind: use === "cash" ? "cash" : "unknown" };
  }
  return { kind: "missing", missing };
}

export const CLOSING_COST_PARTS = PIPELINE_FIELDS.filter((f) => f.closingCostPart).map((f) => f.id);

export type ClosingCosts =
  | { source: "parts"; totalMan: number; parts: string[] }
  | { source: "manual"; totalMan: number }
  | { source: "missing" };

/** 諸費用: 内訳が1つでもあれば内訳の合計（formula）、無ければ手で入れた合計。どちらも無ければ未入力（0にしない） */
export function closingCosts(rows: FieldValueRow[]): ClosingCosts {
  const m = new Map(rows.map((r) => [r.field_id, r]));
  const parts = CLOSING_COST_PARTS.filter((id) => numberOf(m.get(id)) != null);
  if (parts.length) {
    const sum = parts.reduce((a, id) => a + (numberOf(m.get(id)) as number), 0);
    return { source: "parts", totalMan: Math.round(sum * 10) / 10, parts };
  }
  const manual = numberOf(m.get("closing_costs_man"));
  if (manual != null) return { source: "manual", totalMan: manual };
  return { source: "missing" };
}

export type YieldCheck = {
  /** 年家賃 ÷（購入価格＝指値の案＋修繕の実費＋諸費用）×100 */
  computedPct: number | null;
  /** 保守家賃×12÷0.15−修繕の実費−諸費用 */
  capMan: number | null;
  meets15: boolean | null;
  costs: ClosingCosts;
  /** 計算に足りない項目の表示名（諸費用が空なら「諸費用」） */
  missing: string[];
};

/** 修繕後利回りの15%検算と指値の上限。諸費用が空なら計算しない（0として扱わない） */
export function yieldAfterRepairCheck(rows: FieldValueRow[]): YieldCheck {
  const m = new Map(rows.map((r) => [r.field_id, r]));
  const rent = numberOf(m.get("rent_basis_man"));
  const offer = numberOf(m.get("offer_plan_man"));
  const repair = numberOf(m.get("repair_cost_real_man"));
  const costs = closingCosts(rows);
  const cost = costs.source === "missing" ? null : costs.totalMan;
  const missing: string[] = [];
  if (rent == null) missing.push("保守家賃");
  if (offer == null) missing.push("指値の案");
  if (repair == null) missing.push("修繕の実費");
  if (cost == null) missing.push("諸費用");

  const capMan =
    rent != null && repair != null && cost != null
      ? Math.round(((rent * 12) / 0.15 - repair - cost) * 10) / 10
      : null;
  let computedPct: number | null = null;
  if (rent != null && offer != null && repair != null && cost != null && offer + repair + cost > 0) {
    computedPct = Math.round(((rent * 12) / (offer + repair + cost)) * 1000) / 10;
  }
  return {
    computedPct,
    capMan,
    meets15: computedPct == null ? null : computedPct >= 15,
    costs,
    missing,
  };
}

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
function isDate(s: string): boolean {
  if (!DATE_RE.test(s)) return false;
  const d = new Date(`${s}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s;
}

const SOURCE_TYPES = new Set([
  "inbound_mail",
  "outbound_mail",
  "grok",
  "web",
  "deal",
  "manual",
  "formula",
  "pdf",
]);

export type FieldPatch =
  | { ok: true; field_id: string; action: "save"; values: Record<string, unknown> }
  | { ok: true; field_id: string; action: "verify" | "reject"; values: Record<string, unknown> }
  | { ok: false; error: string };

function optText(v: unknown): string | null | undefined {
  if (v === undefined) return undefined;
  if (v === null) return null;
  const s = String(v).trim();
  return s === "" ? null : s;
}

/**
 * 画面からの書き込みを検める。
 * - action=save: 値・根拠・担当・次に確かめる日（渡した列だけ変える）。値を変えたら suggested に戻す
 * - action=verify: status=verified と verified_at を入れる。担当・日は残す
 * - action=reject: status=rejected
 */
export function parseFieldPatch(input: unknown, now: Date = new Date()): FieldPatch {
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return { ok: false, error: "本文がありません" };
  }
  const b = input as Record<string, unknown>;
  const fieldId = typeof b.field_id === "string" ? b.field_id : "";
  const def = pipelineField(fieldId);
  if (!def) return { ok: false, error: `field_id が一覧にありません: ${fieldId || "(空)"}` };
  const action = b.action ?? "save";

  if (action === "verify") {
    return {
      ok: true,
      field_id: fieldId,
      action,
      values: { status: "verified", verified_at: now.toISOString() },
    };
  }
  if (action === "reject") {
    return { ok: true, field_id: fieldId, action, values: { status: "rejected", verified_at: null } };
  }
  if (action !== "save") return { ok: false, error: "action は save | verify | reject" };

  const values: Record<string, unknown> = {};

  const value = optText(b.value);
  if (value !== undefined) {
    if (value === null) {
      values.value_text = null;
      values.value_number = null;
    } else if (def.valueType === "number") {
      const n = Number(value.replace(/,/g, ""));
      if (!Number.isFinite(n)) return { ok: false, error: `${def.label} は数で入れてください` };
      values.value_text = value;
      values.value_number = n;
    } else if (def.valueType === "date") {
      if (!isDate(value)) return { ok: false, error: `${def.label} は YYYY-MM-DD で入れてください` };
      values.value_text = value;
      values.value_number = null;
    } else {
      values.value_text = value;
      values.value_number = null;
    }
    // 値を変えたら確かめ直し（担当・日は残す）
    values.status = "suggested";
    values.verified_at = null;
  }

  for (const k of ["source_ref", "source_excerpt", "check_owner"] as const) {
    const v = optText(b[k]);
    if (v !== undefined) values[k] = v;
  }
  if (b.source_type !== undefined) {
    const st = String(b.source_type);
    if (!SOURCE_TYPES.has(st)) return { ok: false, error: `source_type が違います: ${st}` };
    values.source_type = st;
  }
  const due = optText(b.check_due);
  if (due !== undefined) {
    if (due !== null && !isDate(due)) return { ok: false, error: "次に確かめる日は YYYY-MM-DD" };
    values.check_due = due;
  }
  if (Object.keys(values).length === 0) return { ok: false, error: "変える列がありません" };
  return { ok: true, field_id: fieldId, action: "save", values };
}

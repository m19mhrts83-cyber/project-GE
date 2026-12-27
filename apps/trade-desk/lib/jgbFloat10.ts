/**
 * 「個人向け国債（変動10年）に回せる額」— 家計B/S の参考1行（アイテム699）。
 *
 * 式: 個人の預金 − 生活費 N か月分 − 今後 M か月の返済・頭金・生活予備（確定済みの支払いを含む）。0 円以下は 0 円。
 * 個人の預金に入れない: 公庫の入金口座・法人の預金・事業の口座（賃貸）・契約者貸付・証券・保険。
 * 入力（口座の一覧・支払い予定）は非公開の設定ファイル config/jgb_float10.private.json（見本: config/jgb_float10.example.json）。
 * 実額はこのファイルにも設定の見本にも書かない。
 *
 * 読めないものを 0 や「基準なし」にしない: 設定が読めない・支払い予定が未入力・預金が古い、は
 * 「未確認の項目」として結果に残し、画面に出す。
 */

import fs from "fs";
import path from "path";
import type { HouseholdBsRow } from "@/lib/householdBsCompose";

export type JgbPlannedOutflow = {
  /** 支払う月 YYYY-MM */
  month: string;
  label: string;
  kind: string;
  /** 確定 = 請求・契約で額と時期が決まっている。見込み = まだ決まっていない */
  status: "確定" | "見込み";
  amount_jpy: number;
};

export type JgbFloat10Config = {
  /** 個人の預金として数える口座（liquidity_accounts.id） */
  deposit_account_ids: string[];
  /** 数えない口座と理由（一覧に残すだけ。計算には使わない） */
  excluded_accounts?: { id: string; reason: string }[];
  /** 生活費を何か月分持つか（既定 6） */
  living_months?: number;
  /** 何か月先までの支払いを引くか（既定 12） */
  horizon_months?: number;
  /** 預金の残高がこの日数より古いと「未確認」（既定 45） */
  stale_days?: number;
  /** unconfirmed = 支払い予定をまだ聞けていない。complete = 全部入れた */
  planned_outflows_status: "unconfirmed" | "complete";
  planned_outflows: JgbPlannedOutflow[];
};

export type JgbAccountBalance = {
  id: string;
  label: string;
  balanceJpy: number | null;
  asOf: string | null;
};

export type JgbFloat10Account = JgbAccountBalance & { stale: boolean };

export type JgbFloat10Result = {
  /** 表示する額。式が 0 以下なら 0。設定が読めない時は null */
  amountJpy: number | null;
  /** 式の値（0 以下も出す） */
  rawJpy: number | null;
  depositJpy: number | null;
  livingMonthlyJpy: number | null;
  livingMonths: number;
  livingJpy: number | null;
  horizonMonths: number;
  plannedJpy: number | null;
  plannedCount: number;
  accounts: JgbFloat10Account[];
  /** 未確認の項目（空なら全部そろっている） */
  unconfirmed: string[];
  /** 未確認が無い */
  complete: boolean;
  /** 式が正で未確認がある時 true（「最大」の額＝未確認の支払いを引く前） */
  upperBound: boolean;
  asOf: string;
};

export const JGB_FLOAT10_ROW_ID = "jgb_float10_capacity";
export const JGB_FLOAT10_LABEL = "個人向け国債（変動10年）に回せる額";

/** 生活費に入れない科目（Greek 接頭辞を除いた先頭の区分。事業・投資・AI） */
const NON_LIVING_PREFIXES = ["19", "21"];
const NON_LIVING_CODES = new Set(["A", "B", "H", "J", "E", "G"]);

export type LivingTxn = {
  txn_date: string;
  category: string | null;
  expense_jpy: number | string | null;
  method?: string | null;
  aggregation?: string | null;
};

/** 科目名から先頭の区分（β.19F.賃貸経営 → "19F"）を取り出す */
export function categoryCode(category: string | null | undefined): string {
  const stripped = String(category ?? "").replace(/^[\u03b1-\u03c9]\./, "");
  return stripped.split(".")[0] ?? "";
}

/** 生活の支出か（事業 19・AI 21・投資や会社費用 A/B/H/J/E/G は除く） */
export function isLivingExpense(t: LivingTxn): boolean {
  if (t.method != null && t.method !== "payment") return false;
  if (t.aggregation != null && t.aggregation !== "常に集計に含める") return false;
  const amount = Number(t.expense_jpy);
  if (!Number.isFinite(amount) || amount <= 0) return false;
  const code = categoryCode(t.category);
  if (!code) return true;
  if (NON_LIVING_CODES.has(code)) return false;
  if (NON_LIVING_PREFIXES.some((p) => code.startsWith(p))) return false;
  return true;
}

function addMonths(ym: string, delta: number): string {
  const [y, m] = ym.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

/** 基準月の前月から数えて months か月ぶんの範囲 [from, to]（YYYY-MM） */
export function livingWindow(asOfMonth: string, months = 12): { from: string; to: string } {
  return { from: addMonths(asOfMonth, -months), to: addMonths(asOfMonth, -1) };
}

/** 生活費の月平均（円）。窓の月数で割る。明細が1件も無ければ null */
export function livingMonthlyAverage(
  txns: LivingTxn[],
  asOfMonth: string,
  months = 12
): number | null {
  const { from, to } = livingWindow(asOfMonth, months);
  let total = 0;
  let n = 0;
  for (const t of txns) {
    const ym = String(t.txn_date).slice(0, 7);
    if (ym < from || ym > to) continue;
    if (!isLivingExpense(t)) continue;
    total += Number(t.expense_jpy);
    n += 1;
  }
  return n === 0 ? null : total / months;
}

function daysBetween(fromYmd: string, to: Date): number {
  const d = new Date(`${fromYmd.slice(0, 10)}T00:00:00+09:00`);
  return Math.floor((to.getTime() - d.getTime()) / 86_400_000);
}

export function computeJgbFloat10(args: {
  config: JgbFloat10Config;
  balances: JgbAccountBalance[];
  livingMonthlyJpy: number | null;
  /** 基準月 YYYY-MM（この月から horizon か月先までの支払いを引く） */
  asOfMonth: string;
  now?: Date;
}): JgbFloat10Result {
  const { config } = args;
  const now = args.now ?? new Date();
  const livingMonths = config.living_months ?? 6;
  const horizonMonths = config.horizon_months ?? 12;
  const staleDays = config.stale_days ?? 45;
  const unconfirmed: string[] = [];

  const byId = new Map(args.balances.map((b) => [b.id, b]));
  const accounts: JgbFloat10Account[] = [];
  let deposit = 0;
  let depositKnown = true;
  for (const id of config.deposit_account_ids) {
    const b = byId.get(id) ?? { id, label: id, balanceJpy: null, asOf: null };
    const stale = b.asOf == null || daysBetween(b.asOf, now) > staleDays;
    accounts.push({ ...b, stale });
    if (b.balanceJpy == null) {
      depositKnown = false;
      unconfirmed.push(`${b.label}の残高が取れていない`);
      continue;
    }
    deposit += b.balanceJpy;
    if (stale) {
      unconfirmed.push(`${b.label}の残高が古い（${b.asOf ? String(b.asOf).slice(0, 10) : "日付なし"}）`);
    }
  }

  const horizonEnd = addMonths(args.asOfMonth, horizonMonths - 1);
  const planned = config.planned_outflows.filter(
    (p) => p.month >= args.asOfMonth && p.month <= horizonEnd
  );
  const plannedJpy = planned.reduce((s, p) => s + p.amount_jpy, 0);
  if (config.planned_outflows_status !== "complete") {
    unconfirmed.push(`今後${horizonMonths}か月の返済・頭金・生活予備が未入力（確定済みの支払いを含む）`);
  }
  if (planned.some((p) => p.status === "見込み")) {
    unconfirmed.push("支払い予定に「見込み」が含まれる");
  }

  if (args.livingMonthlyJpy == null) {
    unconfirmed.push("生活費の月平均が出せない（明細なし）");
  }

  const livingJpy = args.livingMonthlyJpy == null ? null : args.livingMonthlyJpy * livingMonths;
  const rawJpy = !depositKnown || livingJpy == null ? null : deposit - livingJpy - plannedJpy;
  const complete = unconfirmed.length === 0;
  const amountJpy = rawJpy == null ? null : Math.max(0, Math.round(rawJpy));
  return {
    amountJpy,
    rawJpy: rawJpy == null ? null : Math.round(rawJpy),
    depositJpy: depositKnown ? Math.round(deposit) : null,
    livingMonthlyJpy: args.livingMonthlyJpy == null ? null : Math.round(args.livingMonthlyJpy),
    livingMonths,
    livingJpy: livingJpy == null ? null : Math.round(livingJpy),
    horizonMonths,
    plannedJpy: Math.round(plannedJpy),
    plannedCount: planned.length,
    accounts,
    unconfirmed,
    complete,
    upperBound: rawJpy != null && rawJpy > 0 && !complete,
    asOf: now.toISOString().slice(0, 10),
  };
}

/** 家計B/S の rows に入れる1行。設定が読めない時（result=null）も「未確認」の行を残す */
export function jgbFloat10Row(result: JgbFloat10Result | null): HouseholdBsRow {
  if (!result) {
    return {
      id: JGB_FLOAT10_ROW_ID,
      label: JGB_FLOAT10_LABEL,
      quadrant: "asset",
      band: "surplus",
      amountJpy: null,
      countsTowardTotal: false,
      entity: "personal",
      hint: "未確認: 設定ファイル config/jgb_float10.private.json が読めない（0円ではありません）",
    };
  }
  const head = result.upperBound
    ? "最大（未確認の項目を引く前）。"
    : result.amountJpy === 0 && result.rawJpy != null && result.rawJpy <= 0
      ? "式が0円以下のため0円。"
      : "";
  const tail = result.complete ? "" : `未確認の項目あり: ${result.unconfirmed.join(" / ")}`;
  return {
    id: JGB_FLOAT10_ROW_ID,
    label: JGB_FLOAT10_LABEL,
    quadrant: "asset",
    band: "surplus",
    amountJpy: result.amountJpy,
    countsTowardTotal: false,
    entity: "personal",
    asOf: result.asOf,
    source: "jgb_float10",
    hint:
      `個人預金 − 生活費${result.livingMonths}か月 − 今後${result.horizonMonths}か月の支払い。` +
      `名義は個人・個人の余剰から。${head}${tail}`,
  };
}

export function loadJgbFloat10Config(): JgbFloat10Config | null {
  const candidates = [
    path.join(process.cwd(), "..", "..", "config", "jgb_float10.private.json"),
    path.join(process.cwd(), "config", "jgb_float10.private.json"),
  ];
  for (const p of candidates) {
    try {
      if (!fs.existsSync(p)) continue;
      const parsed = JSON.parse(fs.readFileSync(p, "utf8")) as JgbFloat10Config;
      if (!Array.isArray(parsed.deposit_account_ids) || !Array.isArray(parsed.planned_outflows)) {
        return null;
      }
      return parsed;
    } catch {
      return null;
    }
  }
  return null;
}

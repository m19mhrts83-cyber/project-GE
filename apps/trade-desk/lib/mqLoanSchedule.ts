/**
 * 借入の返済表（円・純関数）。残高トラッカーの1点（いつ時点でいくら）から前後へ計算する。
 * 利息は 残高 × 年利 ÷ 12 の円未満切り捨て。元金均等（公庫など）は日割り。
 */

export type ScheduleLoan = {
  id: string;
  name?: string | null;
  principal_jpy?: number | string | null;
  balance_jpy?: number | string | null;
  monthly_payment_jpy?: number | string | null;
  rate_pct?: number | string | null;
  start_date?: string | null;
  category_major?: string | null;
  tags?: string[] | null;
  payload?: Record<string, unknown> | null;
};

export type LoanPayment = {
  date: string;
  payment: number;
  interest: number;
  principal: number;
  balanceAfter: number;
};

function num(v: unknown): number {
  const n = Number(v);
  return v == null || v === "" || !Number.isFinite(n) ? 0 : n;
}
function day(v: unknown): string | null {
  const s = String(v ?? "").slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(s) ? s : null;
}
export function addMonths(date: string, n: number, dayOfMonth?: number): string {
  const [y, m, d] = date.split("-").map(Number);
  const first = new Date(Date.UTC(y!, m! - 1 + n, 1));
  const yy = first.getUTCFullYear();
  const mm = first.getUTCMonth();
  const last = new Date(Date.UTC(yy, mm + 1, 0)).getUTCDate();
  const dd = Math.min(dayOfMonth ?? d!, last);
  return `${yy}-${String(mm + 1).padStart(2, "0")}-${String(dd).padStart(2, "0")}`;
}
export function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(b) - Date.parse(a)) / 86_400_000);
}

export function rateAt(loan: ScheduleLoan, date: string): number {
  const hist = loan.payload?.rateHistory;
  let rate = num(loan.rate_pct);
  if (Array.isArray(hist)) {
    const rows = (hist as { from?: string; rate?: number }[])
      .filter((h) => day(h.from) && Number.isFinite(Number(h.rate)))
      .sort((a, b) => String(a.from).localeCompare(String(b.from)));
    // 10日が休みで13日に引き落とす等のずれがあるので、月で比べる
    const hit = rows.filter((h) => String(h.from).slice(0, 7) <= date.slice(0, 7)).pop();
    if (hit) rate = Number(hit.rate);
  }
  return rate;
}

/** 元金均等か（契約回数 × 月の元金 ≒ 借入額） */
export function isLevelPrincipal(loan: ScheduleLoan): boolean {
  const term = num(loan.payload?.termMonths);
  const pay = num(loan.monthly_payment_jpy);
  const principal = num(loan.principal_jpy);
  if (term <= 0 || pay <= 0 || principal <= 0) return false;
  return Math.ceil(principal / pay) === term;
}

export type LoanScheduleInfo = {
  /** 残高の1点が使えたか。使えない時は借入額から計算する */
  anchored: boolean;
  /** 残高そのものが試算の印つき */
  balanceIsEstimate: boolean;
  payments: LoanPayment[];
  principalAt: (date: string) => number;
};

/** through までの返済表を作る（将来分も同じ条件で伸ばす） */
export function buildLoanSchedule(
  loan: ScheduleLoan,
  through: string
): LoanScheduleInfo {
  const p = loan.payload ?? {};
  const start = day(loan.start_date) ?? day(p.startDate);
  const principal = num(loan.principal_jpy);
  const balance = num(loan.balance_jpy);
  const pay = num(loan.monthly_payment_jpy);
  const asOf = day(p.asOf);
  const est = p.balanceIsEstimate === true;
  const none = (bal: number): LoanScheduleInfo => ({
    anchored: false,
    balanceIsEstimate: est,
    payments: [],
    principalAt: (d) => (start && d < start ? 0 : bal),
  });
  if (!start || pay <= 0 || (principal <= 0 && balance <= 0)) return none(balance || principal);

  const first = day(p.firstPaymentDate) ?? addMonths(start, 1);
  const payDay = num(p.paymentDay) || Number(first.slice(8, 10));
  const level = isLevelPrincipal(loan);
  // 開始日より前の日付で残高が減っている等、日付の合わない1点は使わない
  const anchored =
    asOf != null && balance > 0 && !(asOf < first && balance < principal) && !level;

  const dates: string[] = [];
  for (let i = 0; i < 720; i++) {
    const d = addMonths(first, i, payDay);
    if (d > through) break;
    dates.push(d);
  }

  const payments: LoanPayment[] = [];
  const step = (bal: number, date: string, prev: string, isFirst: boolean) => {
    const rate = rateAt(loan, date);
    if (level) {
      const term = num(p.termMonths);
      const cut = isFirst ? principal - pay * (term - 1) : pay;
      const pr = Math.min(bal, cut);
      const it = Math.floor((bal * rate * daysBetween(prev, date)) / 36_500);
      return { payment: pr + it, interest: it, principal: pr, balanceAfter: bal - pr };
    }
    const it = Math.floor((bal * rate) / 1200);
    const pr = Math.min(bal, Math.max(0, pay - it));
    return { payment: pr + it, interest: it, principal: pr, balanceAfter: bal - pr };
  };

  if (!anchored) {
    let bal = principal || balance;
    let prev = start;
    dates.forEach((d, i) => {
      if (bal <= 0) return;
      const s = step(bal, d, prev, i === 0);
      payments.push({ date: d, ...s });
      bal = s.balanceAfter;
      prev = d;
    });
  } else {
    const before = dates.filter((d) => d <= asOf!);
    let after = balance;
    const rev: LoanPayment[] = [];
    for (const d of [...before].reverse()) {
      const r = rateAt(loan, d) / 1200;
      let b = Math.round((after + pay) / (1 + r));
      for (let k = 0; k < 6; k++) {
        const diff = after - (b - (pay - Math.floor(b * r)));
        if (diff === 0) break;
        b += diff;
      }
      const it = Math.floor(b * r);
      rev.push({ date: d, payment: pay, interest: it, principal: b - after, balanceAfter: after });
      after = b;
    }
    payments.push(...rev.reverse());
    let bal = balance;
    for (const d of dates.filter((x) => x > asOf!)) {
      if (bal <= 0) break;
      const s = step(bal, d, asOf!, false);
      payments.push({ date: d, ...s });
      bal = s.balanceAfter;
    }
  }

  const opening = payments[0]
    ? payments[0].balanceAfter + payments[0].principal
    : principal || balance;
  return {
    anchored,
    balanceIsEstimate: est,
    payments,
    principalAt: (d) => {
      if (d < start) return 0;
      let bal = opening;
      for (const x of payments) {
        if (x.date > d) break;
        bal = x.balanceAfter;
      }
      return bal;
    },
  };
}

/** その年の利息・元金・年末残高・翌年に返す元金（円） */
export function loanYearFigures(loan: ScheduleLoan, year: number) {
  const s = buildLoanSchedule(loan, `${year + 1}-12-31`);
  const inYear = (y: number) => s.payments.filter((x) => x.date.startsWith(String(y)));
  const sum = (rows: LoanPayment[], k: "interest" | "principal") =>
    rows.reduce((a, x) => a + x[k], 0);
  return {
    interest: sum(inYear(year), "interest"),
    principal: sum(inYear(year), "principal"),
    endBalance: s.principalAt(`${year}-12-31`),
    dueNextYear: sum(inYear(year + 1), "principal"),
    anchored: s.anchored,
  };
}

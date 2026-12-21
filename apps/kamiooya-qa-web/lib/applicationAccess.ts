// 申込シート（オレンジフォーム連携の「【神大家AIナビ】ユーザー管理表」）との照合と、退会・滞納の停止（案A、2026-12-09 第5回運営協議）。
// - 照合キーは「会員番号＋メールアドレス」（申込フォームのメール＝AIナビ新規登録のメール）。氏名・都道府県・電話は使わない。
// - Supabase には平文を置かず、キーのハッシュと、ステータスの振り分け結果（paid/unpaid/withdrawn/unknown）だけを置く
//   （同期は scripts/kamiooya_application_sync.py。取り込みのたびに承認待ちも照らして自動承認する＝kamiooya_application_auto_approve.py、12/21）。
// - ステータス文言の振り分けは config/kamiooya_application_status.json の1か所。
// - ステータスの文言（12/10 運営が案1で了承）: 空欄＝まだ承認しない／支払い済み＝承認／滞納・退会＝当月末まで使え、翌月1日から停止。ステータスが戻れば再び使える。
// - シートに無い人（既存の利用者）は照合の対象外で、今までどおり使える。
import {normalizeMemberNo} from './rosterMatch.ts';

// 停止した人がログインした時の文言（仮。運営の確認後に差し替え）。画面はこの文をそのまま出す。
export const STOPPED_MESSAGE = 'ご利用期間が終了したため、ログインできません。再開をご希望の場合は事務局にお問い合わせください。';

export type ApplicationState = 'paid' | 'unpaid' | 'withdrawn' | 'unknown';
export type ApplicationEntry = {
  key_hash: string;
  state: ApplicationState;
  status_label?: string | null;
  applied_on?: string | null;   // YYYY-MM-DD（JST）
  ever_paid?: boolean | null;
  inactive_since?: string | null; // 退会・滞納に変わった日（同期した日、JST）。支払い済みに戻ると空
};
export type MatchState = 'paid' | 'unpaid' | 'none' | 'duplicate' | 'missing';

export function normalizeEmail(v: unknown): string {
  return String(v ?? '').normalize('NFKC').trim().toLowerCase();
}
export async function applicationKey(memberNo: unknown, email: unknown): Promise<string> {
  const value = normalizeMemberNo(memberNo) + '|' + normalizeEmail(email);
  const bytes = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode('qa-apply-v1\u0000' + value)));
  return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
}

// 日本時間の日付 YYYY-MM-DD
export function jstDate(ms: number): string {
  return new Date(ms + 9 * 3600 * 1000).toISOString().slice(0, 10);
}
// その日の翌月1日
export function firstOfNextMonth(day: string): string {
  const [y, m] = day.split('-').map(Number);
  return m === 12 ? `${y + 1}-01-01` : `${y}-${String(m + 1).padStart(2, '0')}-01`;
}
export function firstOfPrevMonth(day: string): string {
  const [y, m] = day.split('-').map(Number);
  return m === 1 ? `${y - 1}-12-01` : `${y}-${String(m - 1).padStart(2, '0')}-01`;
}

// 停止の始まる日。退会・滞納（unpaid）は変わった日の翌月1日から（12/10 決定版。申込直後の「まだ払っていない」は空欄＝unknown で停止しない）。
export function stopFrom(e: ApplicationEntry | null | undefined): string | null {
  if (!e || !e.inactive_since) return null;
  if (e.state === 'withdrawn' || e.state === 'unpaid') return firstOfNextMonth(e.inactive_since);
  return null;
}
export function isStopped(e: ApplicationEntry | null | undefined, nowMs: number): boolean {
  const from = stopFrom(e);
  return !!from && jstDate(nowMs) >= from;
}

// 管理画面の「申込シート」欄。シートの文言をそのまま出し、AIナビ側の扱いを添える。
export type AccessView = { on_sheet: boolean; state?: ApplicationState; label: string; stop_from?: string; stopped?: boolean };
export function accessView(e: ApplicationEntry | null | undefined, nowMs: number): AccessView {
  if (!e) return { on_sheet: false, label: 'シートになし（既存の利用者）' };
  const label = String(e.status_label || '').trim() || '（空欄）';
  const from = stopFrom(e);
  if (from) return { on_sheet: true, state: e.state, label, stop_from: from, stopped: jstDate(nowMs) >= from };
  return { on_sheet: true, state: e.state, label };
}

// 承認待ちの人を申込シートと照合する。支払い済み → paid、シートにあるが支払い済みでない → unpaid、
// シートに無い → none、承認待ちの中に同じ会員番号が2人以上 → duplicate、番号かメールが空 → missing。
type Pending = { id: string; member_no?: unknown; email?: unknown };
export async function matchApplications(users: Pending[], lookup: (keys: string[]) => Promise<Map<string, ApplicationEntry>>): Promise<Record<string, MatchState>> {
  const count = new Map<string, number>();
  for (const u of users) { const n = normalizeMemberNo(u.member_no); if (n) count.set(n, (count.get(n) || 0) + 1); }
  const out: Record<string, MatchState> = {};
  const keyed: { id: string; key: string }[] = [];
  for (const u of users) {
    const n = normalizeMemberNo(u.member_no), m = normalizeEmail(u.email);
    if (!n || !m) { out[u.id] = 'missing'; continue; }
    if ((count.get(n) || 0) > 1) { out[u.id] = 'duplicate'; continue; }
    keyed.push({ id: u.id, key: await applicationKey(n, m) });
  }
  const found = keyed.length ? await lookup(keyed.map(k => k.key)) : new Map<string, ApplicationEntry>();
  for (const k of keyed) { const e = found.get(k.key); out[k.id] = !e ? 'none' : e.state === 'paid' ? 'paid' : 'unpaid'; }
  return out;
}

// 月初の確認用: 先月の申込件数・今の有効件数・停止件数。ゼロや想定外に人が気づけるよう、注意も返す。
// 取り込みのたびの自動承認（12/21）。最後の回の件数（scripts/kamiooya_application_auto_approve.py が qa_application_meta.auto_approve に書く）と、
// 承認した日（qa_application_auto_approvals.approved_at）。件数だけで、誰かは出さない。
export type AutoApproveInput = { summary?: Record<string, unknown> | null; approved_at?: string[] };
export type AutoApproveView = {
  mode: string; at: string | null; pending: number; matched: number; review: number; review_duplicate: number; review_approved: number;
  switch_off: number; newly_paid: number | null; approved_this_month: number; approved_last_month: number;
};
const num = (v: unknown) => (Number.isFinite(Number(v)) ? Number(v) : 0);
export function autoApproveView(a: AutoApproveInput | null | undefined, nowMs: number): AutoApproveView | null {
  if (!a || (!a.summary && !(a.approved_at || []).length)) return null;
  const s = a.summary || {};
  const today = jstDate(nowMs), thisMonth = today.slice(0, 8) + '01', lastMonth = firstOfPrevMonth(today);
  let thisN = 0, lastN = 0;
  for (const at of a.approved_at || []) {
    const t = Date.parse(at); if (!Number.isFinite(t)) continue;
    const d = jstDate(t);
    if (d >= thisMonth) thisN++; else if (d >= lastMonth) lastN++;
  }
  return {
    mode: String(s.mode || ''), at: typeof s.at === 'string' ? s.at : null, pending: num(s.pending), matched: num(s.approve),
    review: num(s.review_duplicate) + num(s.review_approved), review_duplicate: num(s.review_duplicate), review_approved: num(s.review_approved),
    switch_off: num(s.switch_off), newly_paid: s.newly_paid == null ? null : num(s.newly_paid), approved_this_month: thisN, approved_last_month: lastN,
  };
}

export type MonthlyStats = {
  month: string; applied: number; active: number; stopped: number; stopping: number; unknown: number; waiting: number;
  changed_last_month: number; total: number; synced_at: string | null; warnings: string[]; auto_approve?: AutoApproveView | null;
};
export function monthlyStats(rows: ApplicationEntry[], meta: { synced_at?: string | null; row_count?: number | null } | null, nowMs: number, auto?: AutoApproveInput | null): MonthlyStats {
  const today = jstDate(nowMs);
  const from = firstOfPrevMonth(today), to = today.slice(0, 8) + '01';
  let applied = 0, active = 0, stopped = 0, stopping = 0, unknown = 0, waiting = 0, changed = 0;
  for (const r of rows) {
    if (r.applied_on && r.applied_on >= from && r.applied_on < to) applied++;
    const s = stopFrom(r);
    if (s && today >= s) stopped++;
    else if (s) stopping++;
    else if (r.state === 'paid') active++;
    // 空欄は「まだ承認しない」（通常の状態）。空欄でない想定外の文言だけ注意に出す（12/10 決定版）
    if (r.state === 'unknown') { if (String(r.status_label ?? '').trim()) unknown++; else waiting++; }
    if (r.inactive_since && r.inactive_since >= from && r.inactive_since < to && s) changed++;
  }
  const warnings: string[] = [];
  const synced = meta?.synced_at || null;
  if (!synced) warnings.push('申込シートをまだ読み込んでいません');
  else if (nowMs - Date.parse(synced) > 36 * 3600 * 1000) warnings.push('申込シートの読み込みが36時間以上止まっています');
  if (synced && applied === 0) warnings.push('先月の申込が0件です');
  if (unknown > 0) warnings.push('ステータスが想定外の文言の行が ' + unknown + ' 件あります（自動承認も停止もしていません）');
  const aa = autoApproveView(auto, nowMs);
  if (aa && aa.review > 0) warnings.push('申込シートと支払い済みで一致したが、同じ会員番号が複数・承認済みにいるため自動承認しなかった人が ' + aa.review + ' 人います（承認待ちで確認してください）');
  return { month: from.slice(0, 7), applied, active, stopped, stopping, unknown, waiting, changed_last_month: changed, total: rows.length, synced_at: synced, warnings, auto_approve: aa };
}

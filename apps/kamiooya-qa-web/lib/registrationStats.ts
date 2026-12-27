// 登録人数の推移（管理画面、2026-12-27 松野さん・アイテム670）。件数だけを返し、誰かは返さない。
// - 今日の行は、Raimo の一覧（承認済み・承認待ち）からその場で数える。
// - 過去の日は qa_registration_daily（取り込みのたびに残した件数）。記録が無い日は null（画面は「—」）で、推定しない。
// - 新しい登録は created_at から数える（過去も出せる）。退会・却下した人は一覧に無いので含まない。
import {jstDate} from './applicationAccess.ts';

export type RegistrationDaily = { day: string; total: number; active: number; pending: number; stopped: number; recorded_at?: string | null };
export type RegistrationSource = { daily: RegistrationDaily[]; auto_approved_at: string[] };
export type RegistrationUser = { role?: unknown; created_at?: unknown; stopped?: boolean };
export type RegistrationDay = { day: string; registered: number; total: number | null; active: number | null; pending: number | null; stopped: number | null; auto_approved: number | null };
export type RegistrationTrend = {
  now: { total: number; active: number; pending: number; stopped: number; admins: number };
  recorded_from: string | null; days: RegistrationDay[]; warnings: string[];
};

// Raimo の created_at は日本時間の「2026-12-25 13:33:43」（時差の表記なし）。表記がある時だけ日本時間に直す。
export function registeredDay(v: unknown): string | null {
  const s = String(v ?? '').trim();
  if (/(Z|[+-]\d{2}:?\d{2})$/.test(s) && Number.isFinite(Date.parse(s))) return jstDate(Date.parse(s));
  return /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(0, 10) : null;
}

export function registrationTrend(approved: RegistrationUser[], pending: RegistrationUser[], source: RegistrationSource | null, nowMs: number, length = 30): RegistrationTrend {
  const today = jstDate(nowMs);
  const stopped = approved.filter(u => u.stopped).length;
  const now = { total: approved.length + pending.length, active: approved.length - stopped, pending: pending.length, stopped,
    admins: approved.filter(u => u.role === 'admin' || u.role === 'master_admin').length };
  const registered = new Map<string, number>(), auto = new Map<string, number>();
  const add = (m: Map<string, number>, d: string | null) => { if (d) m.set(d, (m.get(d) || 0) + 1); };
  for (const u of [...approved, ...pending]) add(registered, registeredDay(u.created_at));
  for (const at of source?.auto_approved_at || []) { const t = Date.parse(at); if (Number.isFinite(t)) add(auto, jstDate(t)); }
  const daily = new Map((source?.daily || []).map(r => [String(r.day).slice(0, 10), r]));
  const recordedFrom = [...daily.keys()].sort()[0] || null;
  const days: RegistrationDay[] = [];
  for (let i = 0; i < length; i++) {
    const day = jstDate(nowMs - i * 86400000);
    const r = day === today ? now : daily.get(day);
    days.push({ day, registered: registered.get(day) || 0, total: r ? r.total : null, active: r ? r.active : null, pending: r ? r.pending : null, stopped: r ? r.stopped : null,
      // 登録の瞬間の自動承認は記録を始めた日からしか残っていないので、それより前は 0 と書かない
      auto_approved: recordedFrom && day >= recordedFrom ? auto.get(day) || 0 : null });
  }
  const warnings: string[] = [];
  const last = Math.max(...(source?.daily || []).map(r => Date.parse(String(r.recorded_at || ''))).filter(Number.isFinite), 0);
  if (!source) warnings.push('日ごとの記録を読めませんでした（今日の数と新しい登録だけ表示しています）');
  else if (last && nowMs - last > 36 * 3600 * 1000) warnings.push('日ごとの記録が36時間以上止まっています');
  return { now, recorded_from: recordedFrom, days, warnings };
}

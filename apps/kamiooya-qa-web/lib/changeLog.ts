// 改善履歴（2026-11-11 松野さん）。会員の声を受けて直したことを新しい順に返す。
// 画面に渡すのは日付・直したこと・説明・きっかけだけ（行の id や表示フラグは出さない）。
// 12/11 松野さん「会員の皆さんに見せる改善履歴と、管理者に見せる改善履歴を区分け」:
// 行ごとに見せる相手（audience）を持つ。'members' = 会員全員、'admins' = 管理者だけ。管理者は両方見る。
// 役割はサーバーが会員情報から決める（画面の申告は使わない。lib/loanForum.ts の loanPolicyFor と同じ考え方）。
export type ChangeLogRow = { released_on?: unknown; title?: unknown; body?: unknown; trigger?: unknown; audience?: unknown };
export type ChangeLogAudience = 'members' | 'admins';
const ADMIN_ROLES = ['admin', 'master_admin'];
/** 管理者向けの行も見せてよい人か（運営スタッフと松野さん）。役割が分からなければ会員扱い。 */
export function changeLogAdminFor(role: unknown): boolean {
  return ADMIN_ROLES.includes(String(role ?? ''));
}
/** 列が無い古い行（または未指定）は会員向け＝今までの見え方。知らない値は管理者だけ（会員へ漏らさない側に倒す）。 */
export function changeLogAudience(v: unknown): ChangeLogAudience {
  if (v === undefined || v === null || v === '' || v === 'members') return 'members';
  return 'admins';
}
const s = (v: unknown, n: number) => String(v ?? '').slice(0, n);
export function publicChangeLog(rows: ChangeLogRow[], opts: { admin?: boolean } = {}) {
  const admin = opts.admin === true;
  return (Array.isArray(rows) ? rows : []).slice(0, 200)
    .filter(r => admin || changeLogAudience(r?.audience) === 'members')
    .map(r => {
      const out: { released_on: string; title: string; body: string; trigger: string; admin_only?: true } = {
        released_on: /^\d{4}-\d{2}-\d{2}$/.test(String(r.released_on ?? '')) ? String(r.released_on) : '',
        title: s(r.title, 120), body: s(r.body, 600), trigger: s(r.trigger, 200),
      };
      // 管理者の画面で「管理者向け」の印を出すため。会員への返事には付かない（会員向けの行しか無いので）。
      if (admin && changeLogAudience(r.audience) === 'admins') out.admin_only = true;
      return out;
    }).filter(r => r.title);
}

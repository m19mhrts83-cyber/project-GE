// Explicit lesson requests resolve against the catalogue, before semantic retrieval.
export type LessonRow = Record<string, unknown>;
const normalize = (s: unknown) => String(s || '').normalize('NFKC').toLowerCase()
  .replace(/（動画\d+）|\(動画\d+\)/g, '').replace(/[\s\p{P}\p{S}]/gu, '');
function meta(row: LessonRow): Record<string, unknown> {
  try {
    const value = typeof row.meta_json === 'string' ? JSON.parse(row.meta_json) : row.meta_json;
    return value && typeof value === 'object' ? value as Record<string, unknown> : {};
  }
  catch { return {}; }
}
export function namedLessonRequest(query: string) {
  const urls = [...query.matchAll(/https:\/\/westudy\.co\.jp\/lesson\/([^\s/?#「」『』<>]+)/gi)]
    .map(m => { try { return decodeURIComponent(m[1]); } catch { return m[1]; } });
  const titles = [...query.matchAll(/[「『"]([^「」『』"]{6,200})[」』"]/g)].map(m => normalize(m[1]));
  return { urls: [...new Set(urls)], titles,
    describe: /要約|まとめ|まとめて|内容|解説|説明|教えて/.test(query) };
}
/** 講座を指定した要約の依頼らしいか（答えの使い回しを読む前の軽い見分け。講座一覧は読まない）。
 *  URL・かっこで括った題名・「要約」「まとめ」のどれかがあれば使い回しを読まない（古い答えを返さない）。
 *  見分けを漏れた依頼でも、講座を指定した答えそのものは namedLessonSummary の印で使い回しに保存しない。 */
export function mayBeNamedLessonRequest(query: string): boolean {
  const r = namedLessonRequest(String(query || ''));
  return r.urls.length > 0 || r.titles.length > 0 || /要約|まとめ/.test(String(query || ''));
}
export function resolveNamedLesson(query: string, rows: LessonRow[]): { requested: boolean; rows: LessonRow[] } {
  const request = namedLessonRequest(query), q = normalize(query);
  if (request.urls.length) return { requested: true, rows: rows.filter(row => {
    const m = meta(row);
    return request.urls.includes(String(m.lesson_slug || '')) || request.urls.some(slug =>
      String(m.lesson_url || '').replace(/[?#].*$/, '').replace(/\/$/, '') === 'https://westudy.co.jp/lesson/' + slug);
  }) };
  if (!request.describe) return { requested: false, rows: [] };
  const matches = rows.filter(row => {
    const title = normalize(row.title);
    return title.length >= 6 && (q.includes(title) || request.titles.some(t => t.length >= 6 && title.includes(t)));
  });
  return { requested: matches.length > 0 || (request.titles.length > 0 && /講座|動画|レッスン/.test(query)), rows: matches };
}

// Keep the whole transcript when small; spread bounded excerpts across long lessons.
export function lessonExcerpts<T extends { content: string }>(rows: T[], maxChars = 60000, maxChunks = 160): { rows: T[]; partial: boolean } {
  const partial = rows.length > maxChunks || rows.reduce((n, r) => n + r.content.length, 0) > maxChars;
  if (!partial) return { rows, partial };
  const count = Math.min(rows.length, maxChunks);
  const selected = Array.from({ length: count }, (_, i) => rows[Math.round(i * (rows.length - 1) / Math.max(1, count - 1))]);
  const perChunk = Math.floor(maxChars / count);
  return { rows: selected.map(r => ({ ...r, content: r.content.slice(0, perChunk) })), partial };
}

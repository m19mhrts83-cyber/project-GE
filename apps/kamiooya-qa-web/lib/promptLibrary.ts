// プロンプト集（2026-12-21）。並べた文面とコピーボタンだけ。ナビ側では AI を呼ばない（追加の費用なし）。
// 見える人はスイッチ prompt_library で決める（最初は owner＝松野さんだけ。会員に見える形への切り替えは運営協議の後）。
// 判定はサーバー（raimo-auth の /prompt-library が requireFeature）。画面は /features に従って出し分けるだけ。
// 中身は lib/promptLibraryData.ts の1か所。ここは型と、画面に返す形（長さの上限・欄のそろえ）だけ。
export const PROMPT_LIBRARY_FEATURE = 'prompt_library';

export type PromptLibraryEntry = {
  id: string;
  title: string;
  version: string;
  updated_on: string;
  version_note?: string;
  benefit: string;
  suitable_ai: string;
  prepare: string[];
  prompts: { label: string; text: string }[];
  follow_ups: string[];
  checks: string[];
  forbidden: string[];
  example?: { input: string; output: string; checked: string };
};

const s = (v: unknown, n: number) => String(v ?? '').slice(0, n);
const list = (v: unknown, n: number, max = 10) => (Array.isArray(v) ? v : []).slice(0, max).map(x => s(x, n)).filter(Boolean);

/** 画面に返す形にそろえる。欠けた欄は空、id・題・本文が無い行は出さない。 */
export function publicPromptLibrary(entries: unknown): PromptLibraryEntry[] {
  return (Array.isArray(entries) ? entries : []).slice(0, 50).map((e: any) => {
    const out: PromptLibraryEntry = {
      id: /^[a-z0-9_]{1,40}$/.test(String(e?.id ?? '')) ? String(e.id) : '',
      title: s(e?.title, 80),
      version: s(e?.version, 20),
      updated_on: /^\d{4}-\d{2}-\d{2}$/.test(String(e?.updated_on ?? '')) ? String(e.updated_on) : '',
      benefit: s(e?.benefit, 300),
      suitable_ai: s(e?.suitable_ai, 400),
      prepare: list(e?.prepare, 200),
      prompts: (Array.isArray(e?.prompts) ? e.prompts : []).slice(0, 5)
        .map((p: any) => ({ label: s(p?.label, 40), text: s(p?.text, 12000) })).filter((p: { text: string }) => p.text),
      follow_ups: list(e?.follow_ups, 300),
      checks: list(e?.checks, 300),
      forbidden: list(e?.forbidden, 200),
    };
    if (e?.version_note) out.version_note = s(e.version_note, 300);
    if (e?.example && typeof e.example === 'object') {
      out.example = { input: s(e.example.input, 600), output: s(e.example.output, 1000), checked: s(e.example.checked, 600) };
    }
    return out;
  }).filter(e => e.id && e.title && e.prompts.length > 0);
}

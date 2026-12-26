/**
 * 音声入力の読み替え辞書（Supabase voice_corrections）の確かめカード用。DB を読まない純関数。
 * proposed を松野さんが［そう］［印だけ］［違う］［あとで］で確かめる。行は消さない。
 * まとめて答える画面は /voice-corrections（ホームは5件ずつ）。
 */

export type VoiceVerdict = "yes" | "mark" | "no" | "later";

/** 確認の画面。KPI とホームからここへ来る */
export const VOICE_REVIEW_HREF = "/voice-corrections";

/** 1回で受け取る件数の上限 */
export const VOICE_BATCH_MAX = 200;

export const VOICE_VERDICT: Record<VoiceVerdict, { action: "accept" | "reject" | "snoozed"; status: "confirmed" | "rejected" | null; label: string; toast: string; realWord?: true }> = {
  yes: { action: "accept", status: "confirmed", label: "そう", toast: "確定しました（次から自動で置き換えます）" },
  // 普段も使う言葉: 確定はするが置き換えず、印〔→候補?〕だけ（voice_fix.py の real_word）
  mark: { action: "accept", status: "confirmed", realWord: true, label: "印だけ", toast: "印だけにしました（置き換えず、候補の印を付けます）" },
  no: { action: "reject", status: "rejected", label: "違う", toast: "違うにしました（置き換えも印もしません）" },
  later: { action: "snoozed", status: null, label: "あとで", toast: "あとでにしました（確かめ待ちに残ります）" },
};

export const KIND_LABEL: Record<string, string> = {
  person: "人・ボット",
  company: "会社",
  property: "物件",
  tool: "道具",
  general: "一般",
};

export type VoiceCorrectionRow = {
  id: number;
  wrong_text: string;
  correct_text: string;
  kind: string;
  source?: string | null;
  first_seen?: string | null;
  hits?: number | null;
  status: string;
  note?: string | null;
  /** 実在の語（Zapier など）。confirmed でも置き換えず印だけ */
  real_word?: boolean | null;
};

export function isVoiceVerdict(v: unknown): v is VoiceVerdict {
  return typeof v === "string" && v in VOICE_VERDICT;
}

/** 当たりの多い順 → 古い順（よく出る誤記から確かめる） */
export function orderForReview(rows: VoiceCorrectionRow[]): VoiceCorrectionRow[] {
  return [...rows].sort((a, b) => (b.hits || 0) - (a.hits || 0) || (a.first_seen || "").localeCompare(b.first_seen || "") || a.id - b.id);
}

/** 出典は種類だけ見せる（会話 id や MEMORY のパスは画面に出さない） */
export function sourceLabel(source: string | null | undefined): string {
  const s = String(source || "");
  if (s.startsWith("session:")) return "会話からの推定";
  if (/MEMORY|memory/.test(s)) return "ボットの記憶";
  return s ? "その他" : "—";
}

/** まとめて答える画面で選べる答え（［あとで］は選ばないのと同じなので出さない） */
export const VOICE_BATCH_VERDICTS = ["yes", "mark", "no"] as const satisfies readonly VoiceVerdict[];
export type VoicePicks = Record<number, VoiceVerdict | undefined>;

/** まだ選んでいない行だけに同じ答えを入れる（選んだ物は変えない） */
export function fillRest(picks: VoicePicks, ids: number[], v: VoiceVerdict): VoicePicks {
  const out = { ...picks };
  for (const id of ids) if (!out[id]) out[id] = v;
  return out;
}

/** 確定ボタンの字。例「3件を確定（そう 2・違う 1）」 */
export function picksSummary(picks: VoicePicks): { n: number; text: string } {
  const vals = Object.values(picks).filter(isVoiceVerdict);
  const parts = VOICE_BATCH_VERDICTS.map((v) => [VOICE_VERDICT[v].label, vals.filter((x) => x === v).length] as const).filter(([, n]) => n > 0);
  return { n: vals.length, text: vals.length ? `${vals.length}件を確定（${parts.map(([l, n]) => `${l} ${n}`).join("・")}）` : "答えを選ぶと確定できます" };
}

export type VoiceBatchItem = { id: number; verdict: VoiceVerdict };

/** サーバーで受け取った一括の答えを確かめる。1つでも変なら全部断る（途中まで書かない） */
export function parseBatch(items: unknown): VoiceBatchItem[] | null {
  if (!Array.isArray(items) || !items.length || items.length > VOICE_BATCH_MAX) return null;
  const seen = new Set<number>();
  const out: VoiceBatchItem[] = [];
  for (const it of items) {
    const id = it?.id;
    const verdict = it?.verdict;
    if (!Number.isInteger(id) || id <= 0 || seen.has(id)) return null;
    if (!(VOICE_BATCH_VERDICTS as readonly unknown[]).includes(verdict)) return null;
    seen.add(id);
    out.push({ id, verdict });
  }
  return out;
}

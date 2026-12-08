/**
 * 音声入力の読み替え辞書（Supabase voice_corrections）の確かめカード用。DB を読まない純関数。
 * proposed を松野さんが［そう］［違う］［あとで］で確かめる。行は消さない。
 */

export type VoiceVerdict = "yes" | "no" | "later";

export const VOICE_VERDICT: Record<VoiceVerdict, { action: "accept" | "reject" | "snoozed"; status: "confirmed" | "rejected" | null; label: string; toast: string }> = {
  yes: { action: "accept", status: "confirmed", label: "そう", toast: "確定しました（次から自動で置き換えます）" },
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

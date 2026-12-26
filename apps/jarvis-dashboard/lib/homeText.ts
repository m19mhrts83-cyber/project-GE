/**
 * 見張り（watch_status）の要約に混じる内部の値を、画面に出す所で日本語にする。
 * データ・API の値は変えない。表示用の言い換えだけ。
 * 元の文は scripts/jarvis_glucon_report_check.py が「活動=ready / 成果=none」の形で作る。
 */

/** 下書き状態の内部名 → 日本語。null は「出さない」 */
const DRAFT_STATUS_JA: Record<string, string | null> = {
  none: null,
  draft: "下書き中",
  ready: "準備済",
  queued: "投稿待ち",
  posted: "投稿済",
  skipped: "見送り",
  failed: "失敗",
};

const KIND_JA: Record<string, string> = { 活動: "活動報告", 成果: "成果報告" };

/** 「活動=ready」「成果=none」を日本語にし、意味の無い none は消す */
export function humanizeWatchSummary(text: string | null | undefined): string {
  if (!text) return "";
  const out = text
    .replace(
      /(活動|成果)\s*=\s*([A-Za-z_]+)/g,
      (whole, kind: string, value: string) => {
        const key = value.toLowerCase();
        if (!(key in DRAFT_STATUS_JA)) return whole;
        const ja = DRAFT_STATUS_JA[key];
        return ja ? `${KIND_JA[kind]}は${ja}` : "\u0000";
      },
    )
    // 消した値の前後に残った区切りを片付ける
    .replace(/(?:\s*[／/・,、]\s*)?\u0000/g, "")
    .replace(/\s*[／/]\s*$/, "")
    .replace(/\s+/g, " ")
    .trim();
  return out;
}

/**
 * スカイダイブ（/skydive・アイテム651）。Mac の scripts/jarvis_skydive_snapshot.py が sync_meta `skydive_now` に写した値を読む純関数。
 * 自動で読んだ物と手入力（config/skydive_manual.json）は画面で分けて出す。読めなかった物を「未登録」「0件」と見せない。
 */

export type SkydiveCommandStatus = "verified" | "registered" | "off" | "missing" | "unknown";

export type SkydiveCommand = {
  name: string;
  status: SkydiveCommandStatus;
  shortcut: string | null;
  expected_shortcut: string | null;
  mismatch: boolean;
  only_in_app: boolean | null;
  modified_at: string | null;
  /** 音声コントロールが声で認識した回数。null は記録を読めなかった */
  heard: number | null;
  purpose: string | null;
  verified_on: string | null;
  source: string | null;
};

export type SkydiveJob = {
  title: string;
  prompt: string | null;
  state: string | null;
  created_at: string | null;
  changed_at: string | null;
};

export type SkydivePlannedJob = {
  title: string;
  prompt: string | null;
  status: string;
  verified_on: string | null;
  source: string | null;
};

export type SkydivePayload = {
  generated_at: string;
  voice_control_on: boolean | null;
  commands: SkydiveCommand[];
  jobs: { items: SkydiveJob[]; total: number; dismissed: number } | null;
  app: { version: string | null; reasoning: string | null } | null;
  quota: { text: string; source?: string; url?: string } | null;
  planned_jobs: SkydivePlannedJob[];
  manual_updated_on: string | null;
  problems: string[];
};

/** 写しは約30分ごと。3時間より古ければ「古い」と出す（/ai-usage と同じ線） */
export const SKYDIVE_STALE_MIN = 180;

export const COMMAND_STATUS: Record<SkydiveCommandStatus, { label: string; tone: "ok" | "warn" | "attention" | "info" }> = {
  verified: { label: "動作確認済み", tone: "ok" },
  registered: { label: "登録済み", tone: "info" },
  off: { label: "登録済み・オフ", tone: "warn" },
  missing: { label: "未登録", tone: "attention" },
  unknown: { label: "読めない", tone: "warn" },
};

export function parseSkydive(raw: string | null | undefined): SkydivePayload | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as SkydivePayload;
    if (!v || typeof v !== "object" || !Array.isArray(v.commands)) return null;
    return {
      ...v,
      planned_jobs: Array.isArray(v.planned_jobs) ? v.planned_jobs : [],
      problems: Array.isArray(v.problems) ? v.problems : [],
      jobs: v.jobs && Array.isArray(v.jobs.items) ? v.jobs : null,
    };
  } catch {
    return null;
  }
}

export function skydiveAgeMin(p: SkydivePayload, nowMs: number): number | null {
  const t = Date.parse(p.generated_at);
  return Number.isNaN(t) ? null : Math.max(0, Math.round((nowMs - t) / 60000));
}

/** 先頭の1行。足りない物を先に言う。 */
export function skydiveHeadline(p: SkydivePayload): string {
  const names = (s: SkydiveCommandStatus) => p.commands.filter((c) => c.status === s).map((c) => `「${c.name}」`).join("");
  if (p.commands.some((c) => c.status === "unknown")) return "音声コマンドの設定を読めず、登録の状態は分かりません。";
  const bits: string[] = [];
  if (names("missing")) bits.push(`${names("missing")}はまだ登録されていません。`);
  if (names("off")) bits.push(`${names("off")}は登録済みですがオフです。`);
  if (names("registered")) bits.push(`${names("registered")}は登録済みで、動作確認はまだです。`);
  if (names("verified")) bits.push(`${names("verified")}は動作確認済みです。`);
  return bits.join("") || "スカイダイブの音声コマンドはありません。";
}

export function heardText(c: SkydiveCommand): string | null {
  if (c.status === "missing" || c.status === "unknown") return null;
  if (c.heard == null) return "声で認識した記録は読めない";
  return c.heard > 0 ? `声で認識した記録 ${c.heard}回` : "声で認識した記録なし";
}

export function jobStateLabel(state: string | null): string {
  if (state === "done") return "終わった";
  if (state === "active") return "作業中";
  if (state === "paused") return "一時停止";
  return state || "不明";
}

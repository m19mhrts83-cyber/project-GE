/**
 * 社員の段階（6つ）と、工程ごとの実装の書き方（6つ）の正の表（2026-12-06 松野さん決定）。
 * 元は config/agent_stages.json（Python の scripts/agent_stages.py も同じ物を読む）。人が読む版は
 * docs/AIエージェントチーム/22_運用状態の識別_20261011.md。画面の言葉は段階名を主にし、平易な言い方は小さく添える。
 */
import raw from "../config/agent_stages.json" with { type: "json" };

export type StageKey = "候補" | "設計中" | "製作中" | "運用確認" | "運用" | "停止";
/** 色の鍵。idea＝候補／build＝設計中／make＝製作中／trial＝運用確認／run＝運用／stop＝停止 */
export type StageTone = "idea" | "build" | "make" | "trial" | "run" | "stop";

export type StageRow = {
  key: StageKey;
  icon: string;
  marker: string;
  readme_prefix: string;
  tone: StageTone;
  rank: number | null;
  iketomo: string;
  enter: string;
  next: string;
  plain: string;
};

export type ImplKey = "未着手" | "器だけ" | "試運転" | "稼働" | "手動" | "未確認";
export type ImplRow = { key: ImplKey; tone: string; meaning: string; action: string };

export const STAGES: StageRow[] = raw.stages as StageRow[];
/** 進む順（停止は外）: 候補→設計中→製作中→運用確認→運用 */
export const STAGE_PATH: StageRow[] = STAGES.filter((s) => s.rank !== null).sort((a, b) => (a.rank ?? 0) - (b.rank ?? 0));
/** 一覧の並び（動いている物を上に。止めた物は最後） */
export const STAGE_ORDER_DESC: StageKey[] = [...STAGE_PATH].reverse().map((s) => s.key).concat("停止" as StageKey);

export const IMPLS: ImplRow[] = raw.implementation as ImplRow[];
export const IMPL_KEYS: ImplKey[] = IMPLS.map((x) => x.key);

/** registry の status（理由つき「停止（…）」「廃止（…）」も）を6つへ寄せる。読めなければ null */
export function baseStage(status: string | null | undefined): StageKey | null {
  const t = String(status || "").trim() || "候補";
  for (const k of ["運用確認", "設計中", "製作中", "運用", "停止", "候補"] as StageKey[]) {
    if (t === k || t.startsWith(k + "（") || t.startsWith(k + "(")) return k;
  }
  if (t.startsWith("廃止")) return "停止";
  return null;
}

export function stageOf(status: string | null | undefined): StageRow | null {
  const k = baseStage(status);
  return k ? STAGES.find((s) => s.key === k) || null : null;
}

export function stageTone(status: string | null | undefined): StageTone | "unk" {
  return stageOf(status)?.tone || "unk";
}

/** 工程の implementation を6つへ寄せる。古い書き方（実装済・一部・未実装(提案)）も読む（写しは Python が寄せ済み） */
export function implKind(v: string | null | undefined): ImplKey {
  const t = String(v || "").trim();
  for (const k of IMPL_KEYS) if (t === k || t.startsWith(k + "（") || t.startsWith(k + "(")) return k;
  if (t.startsWith("未実装")) return "未着手";
  if (t.startsWith("手動")) return "手動";
  if (t.startsWith("一部")) return "器だけ";
  if (t.startsWith("実装済")) return /本番未確認|未確認|初回|未検証/.test(t) ? "試運転" : "稼働";
  return "未確認";
}

export function implRow(v: string | null | undefined): ImplRow {
  const k = implKind(v);
  return IMPLS.find((x) => x.key === k)!;
}

/** 工程の進み具合の1行（例「13工程中 稼働2・試運転5・未着手6」）。0件の書き方は出さない */
export function implProgressLine(byImpl: Partial<Record<string, number>>, total: number): string {
  const order: ImplKey[] = ["稼働", "試運転", "器だけ", "手動", "未着手", "未確認"];
  const parts = order.filter((k) => (byImpl[k] || 0) > 0).map((k) => `${k}${byImpl[k]}`);
  return `${total}工程中 ${parts.join("・") || "—"}`;
}

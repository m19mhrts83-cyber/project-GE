/** 段階（6つ）・工程ごとの実装（6つ）の言葉と色。正の表 config/agent_stages.json（lib/agentStages.ts）から。社員ページ app/agent-team/[id]/page.tsx と同じ */
import { IMPLS, STAGES } from "@/lib/agentStages";

/** 段階ごとの平易な言い方（段階名を主にし、これは小さく添える） */
export const STATUS_PLAIN: Record<string, string> = Object.fromEntries(STAGES.map((s) => [s.key, s.plain]));
export const STATUS_TONE: Record<string, string> = Object.fromEntries(STAGES.map((s) => [s.key, s.tone]));
export const IMPL_TONE: Record<string, string> = Object.fromEntries(IMPLS.map((x) => [x.key, x.tone]));
export const ACTOR_WORD: Record<string, string> = { 人: "人", AI: "AI", プログラム: "決まった手順", 外部サービス: "外のサービス", 未確認: "確かめていない" };

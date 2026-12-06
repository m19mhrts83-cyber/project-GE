/**
 * 社員ビルダーのデモ（ログイン無し・見本データだけ。2026-12-06）のデータの読み口。
 * 中身は scripts/agent_builder_demo.py が見本チーム（架空）から作る demo/data/。本物の data/ は読まない。
 */
import team from "@/demo/data/team.json";
import org from "@/demo/data/org.json";
import ledger from "@/demo/data/ledger.json";
import { DEMO_FLOWS } from "@/demo/data/flows";
import { summarizeFlow, type AgentFlowPayload, type AgentFlowSummary } from "@/lib/agentFlow";
import type { OrgSkeleton } from "@/lib/agentOrg";
import type { RoomLedger } from "@/lib/agentRoomLedger";
import type { BuilderWords } from "@/components/agent-team/builder/words";

export type DemoAgent = (typeof team.agents)[number];
export type DemoDept = (typeof team.departments)[number];

export const DEMO_OWNER: string = team.owner || "オーナー";
export const DEMO_TEAM = team;
export const DEMO_ORG = org as unknown as OrgSkeleton;
/** 室の台帳・年代記（見本の review_log と登記簿の history から。無い所では null） */
export const DEMO_LEDGER = (ledger as unknown as RoomLedger | null) ?? null;

/** 部品に出す呼び名（この家の「大佐」「チャッピー」などを一般の言葉に） */
export const DEMO_WORDS: BuilderWords = {
  fixWho: "まとめ役",
  fixWhere: "AI のコーディング道具のチャット",
  reviewer: "ChatGPT",
  rebuild: "作り直しのコマンドで",
  ledger: !!DEMO_LEDGER,
};

export function demoAgents(): DemoAgent[] {
  return team.agents;
}

export function demoAgent(id: string): DemoAgent | null {
  return team.agents.find((a) => a.id === id) ?? null;
}

export function demoFlow(id: string): AgentFlowPayload | null {
  return DEMO_FLOWS[id] ?? null;
}

export function demoFlowSummaries(): Record<string, AgentFlowSummary> {
  return Object.fromEntries(Object.entries(DEMO_FLOWS).map(([id, p]) => [id, summarizeFlow(p)]));
}

/** 報告の行（デモはチャットのチャンネル1つだけ。登記簿の report から） */
export function demoRoutes(a: DemoAgent): { what: string; tool: string; channel: string; note: string; channelId: string }[] {
  const ch = (a.report || "").replace(/^#/, "");
  return ch ? [{ what: "主な報告", tool: "Slack", channel: `#${ch}`, note: "", channelId: ch }] : [];
}

/** いつ動くか（flow.json の plain.when。無ければ登記簿のきっかけ・時刻） */
export function demoWhen(a: DemoAgent, p: AgentFlowPayload | null): string[] {
  const w = p?.flow.plain?.when || [];
  if (w.length) return w;
  return [a.schedule || a.trigger].filter(Boolean);
}

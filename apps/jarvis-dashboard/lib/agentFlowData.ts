import { AGENT_BUILDER, AGENT_FLOWS } from "@/data/agentFlows";
import { summarizeFlow, type AgentFlowPayload, type AgentFlowSummary } from "@/lib/agentFlow";

/** 社員の工程（flow.json の写し）。無ければ null */
export function getAgentFlow(id: string): AgentFlowPayload | null {
  return AGENT_FLOWS[id] ?? null;
}

/** 一覧・組織図用の要約（id → 工程数など） */
export function getAgentFlowSummaries(): Record<string, AgentFlowSummary> {
  const out: Record<string, AgentFlowSummary> = {};
  for (const [id, p] of Object.entries(AGENT_FLOWS)) out[id] = summarizeFlow(p);
  return out;
}

export function getAgentBuilderInfo() {
  return AGENT_BUILDER;
}

// 生成物（手で直さない）: python scripts/agent_builder_demo.py
// 正本は docs/AIエージェントチーム/社員ビルダー/見本チーム/（架空の見本）。

import type { AgentFlowPayload } from "@/lib/agentFlow";
import f121 from "./flows/121.json";
import f122 from "./flows/122.json";
import f123 from "./flows/123.json";
import f221 from "./flows/221.json";
import f222 from "./flows/222.json";
import f321 from "./flows/321.json";

export const DEMO_FLOWS: Record<string, AgentFlowPayload> = {
  "121": f121 as unknown as AgentFlowPayload,
  "122": f122 as unknown as AgentFlowPayload,
  "123": f123 as unknown as AgentFlowPayload,
  "221": f221 as unknown as AgentFlowPayload,
  "222": f222 as unknown as AgentFlowPayload,
  "321": f321 as unknown as AgentFlowPayload,
};

// 生成物（手で直さない）: python scripts/agent_builder_prompt.py --export
// 正本は各社員フォルダの flow.json。ここは画面用の写し。

import type { AgentBuilderInfo, AgentFlowPayload } from "@/lib/agentFlow";
import builder from "./builder.json";
import f311 from "./311.json";
import f613 from "./613.json";
import f614 from "./614.json";

export const AGENT_FLOWS: Record<string, AgentFlowPayload> = {
  "311": f311 as unknown as AgentFlowPayload,
  "613": f613 as unknown as AgentFlowPayload,
  "614": f614 as unknown as AgentFlowPayload,
};

export const AGENT_BUILDER = builder as unknown as AgentBuilderInfo;

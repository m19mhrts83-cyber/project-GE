// 生成物（手で直さない）: python scripts/agent_builder_prompt.py --export
// 正本は各社員フォルダの flow.json。ここは画面用の写し。

import type { AgentBuilderInfo, AgentFlowPayload } from "@/lib/agentFlow";
import builder from "./builder.json";
import f111 from "./111.json";
import f112 from "./112.json";
import f113 from "./113.json";
import f114 from "./114.json";
import f115 from "./115.json";
import f116 from "./116.json";
import f117 from "./117.json";
import f118 from "./118.json";
import f119 from "./119.json";
import f211 from "./211.json";
import f311 from "./311.json";
import f312 from "./312.json";
import f314 from "./314.json";
import f315 from "./315.json";
import f317 from "./317.json";
import f318 from "./318.json";
import f319 from "./319.json";
import f511 from "./511.json";
import f512 from "./512.json";
import f513 from "./513.json";
import f514 from "./514.json";
import f515 from "./515.json";
import f516 from "./516.json";
import f611 from "./611.json";
import f612 from "./612.json";
import f613 from "./613.json";
import f614 from "./614.json";
import f615 from "./615.json";
import f616 from "./616.json";
import f617 from "./617.json";
import f711 from "./711.json";
import f712 from "./712.json";
import f713 from "./713.json";
import f714 from "./714.json";
import f715 from "./715.json";
import f811 from "./811.json";
import f812 from "./812.json";
import f814 from "./814.json";
import f815 from "./815.json";
import f816 from "./816.json";
import f817 from "./817.json";

export const AGENT_FLOWS: Record<string, AgentFlowPayload> = {
  "111": f111 as unknown as AgentFlowPayload,
  "112": f112 as unknown as AgentFlowPayload,
  "113": f113 as unknown as AgentFlowPayload,
  "114": f114 as unknown as AgentFlowPayload,
  "115": f115 as unknown as AgentFlowPayload,
  "116": f116 as unknown as AgentFlowPayload,
  "117": f117 as unknown as AgentFlowPayload,
  "118": f118 as unknown as AgentFlowPayload,
  "119": f119 as unknown as AgentFlowPayload,
  "211": f211 as unknown as AgentFlowPayload,
  "311": f311 as unknown as AgentFlowPayload,
  "312": f312 as unknown as AgentFlowPayload,
  "314": f314 as unknown as AgentFlowPayload,
  "315": f315 as unknown as AgentFlowPayload,
  "317": f317 as unknown as AgentFlowPayload,
  "318": f318 as unknown as AgentFlowPayload,
  "319": f319 as unknown as AgentFlowPayload,
  "511": f511 as unknown as AgentFlowPayload,
  "512": f512 as unknown as AgentFlowPayload,
  "513": f513 as unknown as AgentFlowPayload,
  "514": f514 as unknown as AgentFlowPayload,
  "515": f515 as unknown as AgentFlowPayload,
  "516": f516 as unknown as AgentFlowPayload,
  "611": f611 as unknown as AgentFlowPayload,
  "612": f612 as unknown as AgentFlowPayload,
  "613": f613 as unknown as AgentFlowPayload,
  "614": f614 as unknown as AgentFlowPayload,
  "615": f615 as unknown as AgentFlowPayload,
  "616": f616 as unknown as AgentFlowPayload,
  "617": f617 as unknown as AgentFlowPayload,
  "711": f711 as unknown as AgentFlowPayload,
  "712": f712 as unknown as AgentFlowPayload,
  "713": f713 as unknown as AgentFlowPayload,
  "714": f714 as unknown as AgentFlowPayload,
  "715": f715 as unknown as AgentFlowPayload,
  "811": f811 as unknown as AgentFlowPayload,
  "812": f812 as unknown as AgentFlowPayload,
  "814": f814 as unknown as AgentFlowPayload,
  "815": f815 as unknown as AgentFlowPayload,
  "816": f816 as unknown as AgentFlowPayload,
  "817": f817 as unknown as AgentFlowPayload,
};

export const AGENT_BUILDER = builder as unknown as AgentBuilderInfo;

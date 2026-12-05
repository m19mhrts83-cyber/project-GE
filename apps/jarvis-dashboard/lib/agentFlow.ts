/**
 * 社員ビルダー（2026-12-06）: 社員フォルダの flow.json から作った画面用の写しを読む。
 * 写しは scripts/agent_builder_prompt.py --export（status sync でも作る）。ここでは読むだけ。
 * flow.json が無い社員は null（詳細ページは今の表示のまま）。
 */

export type FlowActor = "人" | "AI" | "プログラム" | "外部サービス" | "未確認";
export type FlowImpl = "実装済" | "一部" | "手動" | "未実装" | "未確認";
export type FlowEdgeKind = "normal" | "branch" | "retry" | "next_run";

export type FlowNode = {
  id: string;
  source_id: string;
  number: number;
  lane: string;
  title: string;
  actor: FlowActor;
  executor: string;
  runtime_ai: boolean | null;
  implementation: FlowImpl;
  implementation_raw: string;
  confirmed: string;
  run_state: string;
  trigger: string;
  input: string;
  process: string;
  output: string;
  screen: string;
  report: string;
  success: string;
  partial: string;
  failure: string;
  decision: string;
  evidence: string;
  artifacts: { path: string; kind: string }[];
  uses: string[];
};

export type FlowEdge = {
  from: string;
  to: string;
  condition: string;
  kind: FlowEdgeKind;
  status: string;
  max_retry?: number;
  stop_condition?: string;
};

export type ReviewLogRow = { date: string; change: string; by: string; source_url: string };

export type AgentFlow = {
  schema_version: number;
  agent_id: string;
  flow_id: string;
  flow_json_path: string;
  title: string;
  purpose: string;
  version: string;
  reference_date: string;
  state: "draft" | "confirmed";
  confirmed_by: string;
  confirmed_at: string;
  source: { kind?: string; flow_id?: string; share_id?: string; fetched_at?: string; note?: string } | null;
  lanes: { id: string; title: string; count: number }[];
  nodes: FlowNode[];
  edges: FlowEdge[];
  decided: string[];
  unconfirmed: string[];
  acceptance: string[];
  review_log: ReviewLogRow[];
  counts: {
    nodes: number;
    edges: number;
    runtime_ai: number;
    runtime_ai_unknown: number;
    actor_unconfirmed: number;
    unfilled_nodes: number;
    by_impl: Record<FlowImpl, number>;
    by_kind: Record<FlowEdgeKind, number>;
  };
};

export type AgentFlowPayload = {
  generated_by: string;
  source_note: string;
  mode: "new" | "diff" | "stopped";
  flow: AgentFlow;
  mermaid: { normal: string; all: string };
  prompts: { own: string; share: string; review: string; lanes?: Record<string, string> } | null;
  node_fix_prompts: Record<string, string>;
  links: Record<string, string>;
};

export type AgentBuilderInfo = {
  generated_by: string;
  source_note: string;
  install: { name: string; need: string; why: string }[];
  profile_example: string;
  hearing_prompt: string;
  profile: Record<string, string>;
};

/** 一覧・組織図に出す小さな要約（クライアントへ全文を送らない） */
export type AgentFlowSummary = {
  nodes: number;
  state: "draft" | "confirmed";
  actor_unconfirmed: number;
  source: string;
};

export const ACTOR_ICON: Record<string, string> = {
  人: "👤",
  AI: "🤖",
  プログラム: "⚙️",
  外部サービス: "🌐",
  未確認: "❔",
};

export const ACTOR_CLASS: Record<string, string> = {
  人: "human",
  AI: "ai",
  プログラム: "prog",
  外部サービス: "ext",
  未確認: "unk",
};

/** 反映の仕方（詳細ページに小さく出す）。flow.json → PR → マージで自動作り直し → Vercel */
export const FLOW_REFLECT_NOTE =
  "flow.json を会話で直して PR → main にマージすると、GitHub Actions（agent-team-sync）が写しを作り直し、Vercel の再ビルドで画面に出ます。手元で先に見るなら python scripts/agent_builder_prompt.py --export。";

/** 次の工程（ふつうの流れ・分かれ道）。再生の「次はどこへ」に使う */
export function nextSteps(flow: AgentFlow, nodeId: string): { node: FlowNode; edge: FlowEdge }[] {
  const byId = new Map(flow.nodes.map((n) => [n.id, n]));
  return flow.edges
    .filter((e) => e.from === nodeId && (e.kind === "normal" || e.kind === "branch"))
    .map((e) => ({ edge: e, node: byId.get(e.to)! }))
    .filter((x) => x.node);
}

export function summarizeFlow(p: AgentFlowPayload): AgentFlowSummary {
  return {
    nodes: p.flow.counts.nodes,
    state: p.flow.state,
    actor_unconfirmed: p.flow.counts.actor_unconfirmed,
    source: p.flow.source?.kind || "flow.json",
  };
}

/**
 * 社員ビルダー（2026-12-06）: 社員フォルダの flow.json から作った画面用の写しを読む。
 * 写しは scripts/agent_builder_prompt.py --export（status sync でも作る）。ここでは読むだけ。
 * flow.json が無い社員は null（詳細ページは今の表示のまま）。
 */

export type FlowActor = "人" | "AI" | "プログラム" | "外部サービス" | "未確認";
/** 工程ごとの実装（6つ・2026-12-06）。正の表は config/agent_stages.json */
export type FlowImpl = "未着手" | "器だけ" | "試運転" | "稼働" | "手動" | "未確認";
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
  /** 6つへ移し替える前の書き方（2026-12-06 の移し替えで残したメモ） */
  implementation_memo?: string;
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
  /** 人向けの工程名（flow.json の plain_title。空なら画面で工程名から括弧を落とす） */
  plain_title?: string;
};

/** 人向けの層（社員ページの上半分）。flow.json の plain。専門用語・ファイル名・ID は入れない決まり */
export type FlowPlain = {
  one_line: string;
  when: string[];
  looks_at: string[];
  outputs: string[];
  owner_judges: string[];
};

export type FlowEdge = {
  from: string;
  to: string;
  condition: string;
  /** 人向けの条件（flow.json の plain_condition。無ければ condition） */
  plain_condition?: string;
  kind: FlowEdgeKind;
  status: string;
  max_retry?: number;
  stop_condition?: string;
};

/** review_log の1行: date・change（何を）・decided_by（誰の決定で）・why（なぜ）。by・source_url・pr は任意（2026-12-06 室の台帳） */
export type ReviewLogRow = { date: string; change: string; decided_by?: string; why?: string; by: string; source_url: string; pr?: string };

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
  lanes: { id: string; title: string; count: number; plain_title?: string }[];
  nodes: FlowNode[];
  edges: FlowEdge[];
  decided: string[];
  unconfirmed: string[];
  acceptance: string[];
  review_log: ReviewLogRow[];
  plain?: FlowPlain;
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

/** 画面に出す「この依頼文で頼んでいること」（全文と同じ表から Python が作る） */
export type PromptSummary = { title: string; rows: { label: string; items: string[] }[] };
export type PromptSummaries = {
  review: PromptSummary;
  fix: PromptSummary;
  own: PromptSummary;
  /** いけともさんの原文の型が読めた時の概要（読めない時は own） */
  own_iketomo?: PromptSummary;
  loop: { steps: string[]; limit: string };
  slots: { review_result: string; owner_notes: string };
  owner_label: string;
};

export type IketomoParts = {
  vars: Record<string, string>;
  nodes: { number: number; actor: string; title: string; lines: string[] }[];
  house: string;
  source_line: string;
};

export type AgentFlowPayload = {
  generated_by: string;
  source_note: string;
  mode: "new" | "diff" | "stopped";
  flow: AgentFlow;
  /** normal・all は技術の名前の図、plain は人向けの図（平易な工程名・きっかけ・報告の出口） */
  mermaid: { normal: string; all: string; plain?: string };
  /** 工程ごとの合図・報告の出口（Slack のチャンネル id。"slack" はチャンネル未記入） */
  node_channels?: Record<string, string[]>;
  prompts: {
    own: string;
    share: string;
    review: string;
    lanes?: Record<string, string>;
    /** 点検の依頼文に足す「本人の気づき」（欄に書いた時だけ） */
    review_owner_block?: string;
    /** 「flow.json を直す依頼文」のひな形（貼る所は summaries.slots の印のまま） */
    fix_request?: string;
    summaries?: PromptSummaries;
    /** いけともさんの原文の型へ差し込む値（型は Supabase。サーバー側で組み立てる） */
    iketomo?: IketomoParts;
  } | null;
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

/** 人向けの工程名。plain_title が無ければ工程名から括弧書き・先頭の「A:」を落とす（Python の plain_title と同じ） */
export function plainTitle(n: FlowNode): string {
  if (n.plain_title) return n.plain_title;
  const t = n.title.replace(/[（(][^）)]*[）)]/g, "").replace(/^\s*[A-Z]\s*[:：]\s*/, "").replace(/\s+/g, " ").trim();
  return t || n.title;
}

/** 種別（いけとも式の「AIエージェント／ツール／人間」に寄せた言い方） */
export const ACTOR_KIND: Record<string, string> = {
  人: "人間",
  AI: "AI エージェント",
  プログラム: "プログラム（AI なし）",
  外部サービス: "外部サービス",
  未確認: "未確認",
};

export const CHANNEL_WORD: Record<string, string> = { report: "報告", consult: "相談", ops: "異常" };

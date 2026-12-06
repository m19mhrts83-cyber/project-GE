/**
 * 社員ページの型（2026-12-06）: 縦の工程図と、AI に渡す構造化データを flow.json の写しから組み立てる。
 * 画面（FlowMap・社員ページ）とテストで同じ関数を使う。AI は呼ばない。
 * 決まりの正本: docs/AIエージェントチーム/社員ビルダー/社員ページの見せ方の決まり.md
 */
import type { AgentFlow, AgentFlowPayload, FlowEdge, FlowNode } from "./agentFlow";
import { implProgressLine } from "./agentStages.ts";

/** 人向けの工程名（agentFlow.ts の plainTitle と同じ決まり。テストから型なしで読めるよう、ここにも置く） */
function plainTitle(n: FlowNode): string {
  if (n.plain_title) return n.plain_title;
  const t = n.title.replace(/[（(][^）)]*[）)]/g, "").replace(/^\s*[A-Z]\s*[:：]\s*/, "").replace(/\s+/g, " ").trim();
  return t || n.title;
}

export type MapJump = {
  toId: string;
  toNumber: number;
  toTitle: string;
  condition: string;
  kind: FlowEdge["kind"];
  maxRetry?: number;
  stopCondition?: string;
};

export type MapStep = {
  node: FlowNode;
  title: string;
  /** 前に並んだ工程から、ふつうの流れでつながっている（縦の線を実線で描く） */
  linkedFromPrev: boolean;
  /** ふつうの流れで入ってくる線が無い＝ここから始まる */
  isStart: boolean;
  /** ふつうの流れで出ていく線が無い＝ここで終わる */
  isEnd: boolean;
  /** 人が決める工程（判断点） */
  isDecision: boolean;
  /** 次の工程（すぐ下へ進むだけの時は空。分かれ道・飛び先がある時だけ入る） */
  nexts: MapJump[];
  /** 失敗時の戻り（retry）と、次回の基準へ（next_run） */
  returns: MapJump[];
  /** 合図・報告の出口（Slack のチャンネル id） */
  channels: string[];
};

export type MapLane = { id: string; title: string; steps: MapStep[]; decisions: number; channels: string[] };

const FORWARD = (e: FlowEdge) => e.kind === "normal" || e.kind === "branch";

/** 上の層に出してよい英字（サービスの名前・Slack のチャンネル）。これ以外の英字の識別子は技術の名前とみなす */
const PLAIN_WORDS = /slack|report|consult|ops|ai-hub|zaim|notion|line|todoist|jarvis|iphone|mac|yes|no|ok|ng|etc|pdf|qr/gi;
const TECH = /[a-z]+_[a-z]|--[a-z]|\.(py|json|md|ya?ml|sh)\b|\bn\d{2}\b|[A-Za-z]{4,}/;

/**
 * 人向けの層に出す条件。plain_condition があればそれ。無ければ condition をそのまま出すが、
 * 技術の名前（スクリプト名・変数名・フラグ・工程 ID）が入っている時は出さない（詳細・AI 向けの層には元の文が出る）。
 */
export function plainCondition(e: Pick<FlowEdge, "condition" | "plain_condition">): string {
  if (e.plain_condition) return e.plain_condition;
  const c = e.condition || "";
  return TECH.test(c.replace(PLAIN_WORDS, "")) ? "" : c;
}

/** 人向けの層に出してよい文か（技術の名前＝スクリプト名・変数名・フラグ・工程 ID が入っていない）。再生の字幕でも使う */
export function isPlainText(s: string): boolean {
  return !TECH.test((s || "").replace(PLAIN_WORDS, ""));
}

/** 要点の工程: 始まり・松野さんが決める所・知らせる所・終わり。工程の多い図は、まずこれだけを出す */
export const isKeyStep = (s: MapStep) => s.isStart || s.isDecision || s.isEnd || s.channels.length > 0;

export type SummaryRow = { kind: "step"; step: MapStep } | { kind: "gap"; id: string; steps: MapStep[] };

/** 要点だけの並び。要点の間にある工程は「ほか n 工程」の1行にまとめる（押すと開く） */
export function summarize(lanes: MapLane[]): SummaryRow[] {
  const rows: SummaryRow[] = [];
  for (const s of lanes.flatMap((l) => l.steps)) {
    if (isKeyStep(s)) {
      rows.push({ kind: "step", step: s });
      continue;
    }
    const last = rows[rows.length - 1];
    if (last && last.kind === "gap") last.steps.push(s);
    else rows.push({ kind: "gap", id: s.node.id, steps: [s] });
  }
  return rows;
}

/** 番号の順に並べ、線を「すぐ下へ」「飛び先」「戻り」に分ける */
export function buildFlowMap(flow: AgentFlow, nodeChannels: Record<string, string[]> = {}): MapLane[] {
  const byId = new Map(flow.nodes.map((n) => [n.id, n]));
  // 並びは工程の番号の順（図と会話で同じ番号を指せるように）
  const ordered = [...flow.nodes].sort((a, b) => a.number - b.number);
  const jump = (e: FlowEdge): MapJump | null => {
    const to = byId.get(e.to);
    if (!to) return null;
    return {
      toId: to.id,
      toNumber: to.number,
      toTitle: plainTitle(to),
      condition: plainCondition(e),
      kind: e.kind,
      maxRetry: e.max_retry,
      stopCondition: e.stop_condition,
    };
  };
  const steps: MapStep[] = ordered.map((node, i) => {
    const out = flow.edges.filter((e) => e.from === node.id);
    const forward = out.filter(FORWARD);
    const next = ordered[i + 1];
    const prev = ordered[i - 1];
    // すぐ下へ進むだけ（条件なし・行き先が1つ）なら、線だけで足りるので行き先の札は出さない
    const plainFallthrough = forward.length === 1 && next && forward[0].to === next.id && !plainCondition(forward[0]);
    return {
      node,
      title: plainTitle(node),
      linkedFromPrev: !!prev && flow.edges.some((e) => FORWARD(e) && e.from === prev.id && e.to === node.id),
      isStart: !flow.edges.some((e) => FORWARD(e) && e.to === node.id),
      isEnd: forward.length === 0,
      isDecision: node.actor === "人",
      nexts: plainFallthrough ? [] : (forward.map(jump).filter(Boolean) as MapJump[]),
      returns: out.filter((e) => !FORWARD(e)).map(jump).filter(Boolean) as MapJump[],
      channels: nodeChannels[node.id] || [],
    };
  });
  // まとまり（レーン）で区切るのは、番号の順に並べた時に各まとまりが一続きになる時だけ。
  // 飛び飛びになる流れは、区切らずに番号の順で1本に出す（同じ見出しが何度も出ると読みにくい）
  const runs: string[] = [];
  for (const s of steps) if (runs[runs.length - 1] !== s.node.lane) runs.push(s.node.lane);
  const contiguous = new Set(runs).size === runs.length;
  const titleOf = new Map(flow.lanes.map((l) => [l.id, l.plain_title || l.title]));
  const lanes: MapLane[] = contiguous
    ? runs.map((id) => ({ id, title: titleOf.get(id) || id, steps: [], decisions: 0, channels: [] }))
    : [{ id: "all", title: "", steps: [], decisions: 0, channels: [] }];
  const laneById = new Map(lanes.map((l) => [l.id, l]));
  for (const s of steps) {
    const lane = laneById.get(contiguous ? s.node.lane : "all")!;
    lane.steps.push(s);
    if (s.isDecision) lane.decisions += 1;
    for (const c of s.channels) if (!lane.channels.includes(c)) lane.channels.push(c);
  }
  return lanes;
}

export type PageStats = {
  nodes: number;
  /** 出来具合（実装の状態ごとの工程数。0 の物は入れない） */
  impl: { key: string; label: string; n: number }[];
  donePct: number;
  /** 工程の進み具合の1行（例「13工程中 稼働2・試運転5・未着手6」） */
  progress: string;
  decisions: number;
  ai: number;
  unconfirmed: number;
  lastReviewed: string;
  state: "draft" | "confirmed";
};

/** 工程ごとの実装の並び（6つ・正の表 config/agent_stages.json）。進んでいる物を左に。言葉は正の表の名前のまま */
const IMPL_ORDER: [string, string][] = (["稼働", "試運転", "器だけ", "手動", "未着手", "未確認"] as const).map((k) => [k, k]);

/** 頭の帯に出す数字（判断に要る物だけ） */
export function pageStats(flow: AgentFlow): PageStats {
  const c = flow.counts;
  const impl = IMPL_ORDER.map(([key, label]) => ({ key, label, n: c.by_impl[key as keyof typeof c.by_impl] || 0 })).filter(
    (x) => x.n
  );
  const dates = [flow.reference_date, flow.confirmed_at, ...flow.review_log.map((r) => r.date)].filter(Boolean).sort();
  return {
    nodes: c.nodes,
    impl,
    donePct: c.nodes ? Math.round(((c.by_impl["稼働"] || 0) / c.nodes) * 100) : 0,
    progress: implProgressLine(c.by_impl, c.nodes),
    decisions: flow.nodes.filter((n) => n.actor === "人").length,
    ai: flow.nodes.filter((n) => n.actor === "AI").length,
    unconfirmed: flow.unconfirmed.length + c.actor_unconfirmed,
    lastReviewed: dates[dates.length - 1] || "",
    state: flow.state,
  };
}

/** 人向けの文から、記法の印（** と `）を落とす。言い換えはしない */
export function stripMarks(s: string): string {
  return (s || "").replace(/\*\*/g, "").replace(/`/g, "").trim();
}

export type AiRoute = { what: string; tool: string; channel: string; note: string };

/**
 * AI 向けの層の「データでコピー」。flow.json の欄の名前のまま渡す（言い換えない）。
 * 未記入は "未記入" のまま（AI が埋めたふりをしないため、消さない）。
 */
export function aiPageData(
  agent: { id: string; name: string; status: string; path: string; trigger?: string; schedule?: string },
  payload: AgentFlowPayload,
  routes: AiRoute[]
) {
  const f = payload.flow;
  return {
    schema: "agent-page/1",
    agent: {
      id: agent.id,
      name: agent.name,
      status: agent.status,
      folder: agent.path,
      flow_json: f.flow_json_path,
      trigger: agent.trigger || "",
      schedule: agent.schedule || "",
    },
    flow: { version: f.version, reference_date: f.reference_date, state: f.state, purpose: f.purpose },
    report_routes: routes.map((r) => ({ tool: r.tool, channel: r.channel, what: r.what, note: r.note })),
    nodes: f.nodes.map((n) => ({
      id: n.id,
      number: n.number,
      source_id: n.source_id,
      lane: n.lane,
      title: n.title,
      actor: n.actor,
      executor: n.executor,
      runtime_ai: n.runtime_ai,
      implementation: n.implementation,
      confirmed: n.confirmed,
      trigger: n.trigger,
      input: n.input,
      process: n.process,
      output: n.output,
      screen: n.screen,
      report: n.report,
      report_channels: payload.node_channels?.[n.id] || [],
      success: n.success,
      partial: n.partial,
      failure: n.failure,
      decision: n.decision,
      evidence: n.evidence,
      artifacts: n.artifacts,
    })),
    edges: f.edges.map((e) => ({
      from: e.from,
      to: e.to,
      kind: e.kind,
      condition: e.condition,
      ...(e.max_retry != null ? { max_retry: e.max_retry } : {}),
      ...(e.stop_condition ? { stop_condition: e.stop_condition } : {}),
    })),
    decided: f.decided,
    unconfirmed: f.unconfirmed,
  };
}

const cell = (s: unknown) => String(s ?? "").replace(/\|/g, "｜").replace(/\s*\n\s*/g, " ");

/** AI 向けの層の「表でコピー」（Markdown）。工程ごとに1行、線は別の表 */
export function aiPageMarkdown(
  agent: { id: string; name: string; status: string; path: string },
  payload: AgentFlowPayload,
  routes: AiRoute[]
): string {
  const f = payload.flow;
  const byId = new Map(f.nodes.map((n) => [n.id, n.number]));
  const lines = [
    `# ${agent.id} ${agent.name}（${agent.status}）`,
    "",
    `- 正本: ${f.flow_json_path}`,
    `- 版: ${f.version}／基準日: ${f.reference_date}／${f.state === "confirmed" ? "本人確認済み" : "下書き"}`,
    ...routes.map((r) => `- 報告先: ${r.tool} ${r.channel} — ${r.what}${r.note ? `（${r.note}）` : ""}`),
    "",
    "| 番号 | id | 主体 | 工程 | 実行者・道具 | 入力 | 出力・保存先 | だめだった時 | 実装 | 根拠 |",
    "|---|---|---|---|---|---|---|---|---|---|",
    ...f.nodes.map(
      (n) =>
        `| ${n.number} | ${n.id} | ${n.actor} | ${cell(n.title)} | ${cell(n.executor)} | ${cell(n.input)} | ${cell(n.output)} | ${cell(n.failure)} | ${n.implementation} | ${cell(n.evidence)} |`
    ),
    "",
    "| から | へ | 種類 | 条件 |",
    "|---|---|---|---|",
    ...f.edges.map((e) => `| ${byId.get(e.from) ?? e.from} | ${byId.get(e.to) ?? e.to} | ${e.kind} | ${cell(e.condition)} |`),
  ];
  return lines.join("\n");
}

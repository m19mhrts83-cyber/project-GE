/**
 * 社員の流れを「動画のように」再生するための場面と字幕（2026-12-06）。
 * flow.json の写し（trigger・actor・process・output・report・success/failure・戻り）から、決まった型で組み立てる。
 * 再生の時に AI は呼ばない。画面（FlowStory）・動画の書き出し・テストで同じ関数を使う。
 *
 * 字幕の決まり:
 * - 1工程＝1場面。番号の順。最初に「きっかけ」、最後に「知らせる先」の場面を足す
 * - 主体の言い方は型で決める（未確認は「未確認」とはっきり出す）
 * - 「未記入」の欄は字幕にしない。技術の名前（スクリプト名・変数名・ID）が入る文は字幕にしない（下の層に元の文がある）
 * - 戻り（retry・次回の基準へ）は、戻る元の工程のすぐ後に、条件つきの場面として出す
 */
import type { AgentFlow, FlowActor, FlowEdge, FlowNode } from "./agentFlow";
import { isPlainText, plainCondition } from "./agentFlowMap.ts";

export type StoryLine = { label: string; text: string; tone?: "ok" | "ng" | "report" | "next" };

export type StoryScene = {
  key: string;
  kind: "trigger" | "step" | "return" | "end";
  /** 主体（きっかけ・終わりは null） */
  actor: FlowActor | null;
  /** 光らせる工程（きっかけ・終わりは null） */
  nodeId: string | null;
  number: number | null;
  /** 戻りの場面: 戻る先 */
  toNodeId?: string;
  toNumber?: number;
  returnKind?: "retry" | "next_run";
  /** 字幕の1行目（だれが・何の場面か） */
  lead: string;
  /** 字幕の2行目（大きく出す） */
  title: string;
  /** 小さく添える行（やる事・出す物・知らせる先・だめな時・次） */
  lines: StoryLine[];
  /** 実装の状態（工程の場面だけ） */
  impl?: string;
  /** 知らせる先（Slack のチャンネル id） */
  channels: string[];
  /** この場面を出しておく長さ（ミリ秒・1倍の時） */
  ms: number;
};

const BLANK = new Set(["", "未記入", "—", "-", "なし"]);
const MAX_LINES = 4;

function plainTitleOf(n: FlowNode): string {
  if (n.plain_title) return n.plain_title;
  const t = n.title.replace(/[（(][^）)]*[）)]/g, "").replace(/^\s*[A-Z]\s*[:：]\s*/, "").replace(/\s+/g, " ").trim();
  return t || n.title;
}

/** 説明欄の「■入力: …」の形（117 など）から欄を拾う */
function bulletFields(process: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of (process || "").matchAll(/■\s*([^:：\n]+)[:：]\s*([^\n■]+)/g)) out[m[1].trim()] = m[2].trim();
  return out;
}

/**
 * 字幕に出せる1文へ整える。最初の1文だけ・記法の印と【…】の前置きを落とす・長ければ切る。
 * 「未記入」と、技術の名前が入る文は出さない（空を返す）。
 */
export function captionText(raw: string | undefined, max = 64): string {
  let t = (raw || "").split(/\n/)[0] || "";
  t = t.replace(/\*\*/g, "").replace(/`/g, "").replace(/^(【[^】]*】\s*)+/, "").replace(/[（(]FlowForge の補足[^）)]*[）)]/g, "");
  t = t.split("■")[0].replace(/\s+/g, " ").trim();
  if (BLANK.has(t)) return "";
  const first = t.match(/^[^。]+。?/)?.[0] || t;
  t = first.replace(/。$/, "");
  if (!t || BLANK.has(t) || !isPlainText(t)) return "";
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

/** 主体ごとの言い方（字幕の1行目）。実行時に AI を呼ぶかも、分かっている時だけ言う */
export function actorLead(n: Pick<FlowNode, "actor" | "runtime_ai">, ownerLabel: string): string {
  switch (n.actor) {
    case "人":
      return `ここは人 — ${ownerLabel}が決める`;
    case "AI":
      return "ここは AI がやる";
    case "プログラム":
      return n.runtime_ai === true ? "ここはプログラム（途中で AI を呼ぶ）" : n.runtime_ai === false ? "ここはプログラム（AI は呼ばない）" : "ここはプログラム（AI を呼ぶかは未確認）";
    case "外部サービス":
      return "ここは外のサービスが動く";
    default:
      return "未確認 — だれがやるかは、まだ確かめていない";
  }
}

const channelWord = (c: string) => (c === "slack" ? "Slack" : `Slack #${c}`);

function durationOf(title: string, lines: StoryLine[]): number {
  const chars = title.length + lines.reduce((s, l) => s + l.label.length + l.text.length, 0);
  return Math.max(2600, Math.min(7000, 1800 + chars * 55));
}

const isReturn = (e: FlowEdge) => e.kind === "retry" || e.kind === "next_run";

function stepLines(n: FlowNode, flow: AgentFlow, channels: string[], byId: Map<string, FlowNode>): StoryLine[] {
  const b = bulletFields(n.process);
  const pick = (v: string, ...keys: string[]) => captionText(v) || keys.map((k) => captionText(b[k])).find(Boolean) || "";
  const lines: StoryLine[] = [];
  const doing = captionText(n.process);
  if (doing && doing !== plainTitleOf(n)) lines.push({ label: "やる事", text: doing });
  const out = pick(n.output, "成果物", "保存先");
  if (out) lines.push({ label: "出す物", text: out });
  if (channels.length) {
    lines.push({ label: "知らせる", text: `${channels.map(channelWord).join("・")} へ`, tone: "report" });
  } else {
    const rep = pick(n.report, "報告先");
    if (rep) lines.push({ label: "知らせる", text: rep, tone: "report" });
  }
  const ok = captionText(n.success);
  const ng = captionText(n.failure);
  const both = !ok && !ng ? captionText(b["成功・失敗条件"]) : "";
  if (ok) lines.push({ label: "うまくいったら", text: ok, tone: "ok" });
  if (ng) lines.push({ label: "だめな時", text: ng, tone: "ng" });
  else if (!ok && both) lines.push({ label: "成功／失敗", text: both });
  // 次: 分かれ道がある時だけ（すぐ下へ進むだけなら言わない）
  // 戻り（retry・next_run）以外は、種類を問わず「次」に出す（知らない種類の矢印も落とさない）
  const forward = flow.edges.filter((e) => e.from === n.id && !isReturn(e));
  if (forward.length > 1 || forward.some((e) => plainCondition(e))) {
    const parts = forward
      .map((e) => {
        const to = byId.get(e.to);
        if (!to) return "";
        const c = plainCondition(e);
        return c ? `${c} → ${to.number}` : `${to.number} へ`;
      })
      .filter(Boolean);
    if (parts.length) lines.push({ label: "次", text: parts.join("／"), tone: "next" });
  }
  // 多すぎると読めないので、分かれ道と知らせる先を残して前から MAX_LINES 行
  if (lines.length <= MAX_LINES) return lines;
  const keep = lines.filter((l) => l.tone === "next" || l.tone === "report");
  const rest = lines.filter((l) => !keep.includes(l)).slice(0, Math.max(0, MAX_LINES - keep.length));
  return lines.filter((l) => keep.includes(l) || rest.includes(l));
}

function returnScene(e: FlowEdge, from: FlowNode, to: FlowNode): StoryScene {
  const cond = plainCondition(e).replace(/^【[^】]*】\s*/, "");
  const next = e.kind === "next_run";
  const lines: StoryLine[] = [];
  if (cond) lines.push({ label: "条件", text: cond });
  if (e.max_retry != null) lines.push({ label: "回数", text: `最大 ${e.max_retry} 回まで` });
  const stop = captionText(e.stop_condition);
  if (stop) lines.push({ label: "止める", text: stop, tone: "ng" });
  const title = next ? `次回から、工程 ${to.number}「${plainTitleOf(to)}」の基準へ` : `工程 ${to.number}「${plainTitleOf(to)}」に戻る`;
  return {
    key: `ret-${e.from}-${e.to}-${e.kind}`,
    kind: "return",
    actor: from.actor,
    nodeId: from.id,
    number: from.number,
    toNodeId: to.id,
    toNumber: to.number,
    returnKind: next ? "next_run" : "retry",
    lead: next ? "次回への改善 — 今回はやり直さない" : "戻り — うまくいかない時だけ",
    title,
    lines,
    channels: [],
    ms: durationOf(title, lines),
  };
}

export type StoryInput = {
  flow: AgentFlow;
  nodeChannels?: Record<string, string[]>;
  /** きっかけ（人向けの言葉。plain.when など）。無ければ最初の工程の trigger */
  startLines?: string[];
  /** 最後に知らせる先（人向けの言葉。plain.outputs か、報告先の表） */
  endLines?: string[];
  /** 人の工程の主語（本人の呼び名） */
  ownerLabel?: string;
};

/** 場面の並びを作る: きっかけ → 工程（番号の順。戻りは元の工程のすぐ後）→ 最後に知らせる先 */
export function buildStory({ flow, nodeChannels = {}, startLines = [], endLines = [], ownerLabel = "本人" }: StoryInput): StoryScene[] {
  const ordered = [...flow.nodes].sort((a, b) => a.number - b.number);
  const byId = new Map(flow.nodes.map((n) => [n.id, n]));
  const scenes: StoryScene[] = [];

  const starts = startLines.map((s) => s.trim()).filter(Boolean);
  const firstTrigger = captionText(ordered[0]?.trigger);
  const startTitle = starts[0] || firstTrigger || "きっかけは、まだ書いていません";
  const startRest = starts.slice(1, 4).map((text) => ({ label: "ほかに", text }));
  scenes.push({
    key: "trigger",
    kind: "trigger",
    actor: null,
    nodeId: null,
    number: null,
    lead: "きっかけ",
    title: startTitle,
    lines: startRest,
    channels: [],
    ms: durationOf(startTitle, startRest),
  });

  for (const n of ordered) {
    const channels = nodeChannels[n.id] || [];
    const lines = stepLines(n, flow, channels, byId);
    const title = plainTitleOf(n);
    scenes.push({
      key: `step-${n.id}`,
      kind: "step",
      actor: n.actor,
      nodeId: n.id,
      number: n.number,
      lead: actorLead(n, ownerLabel),
      title,
      lines,
      impl: n.implementation,
      channels,
      ms: durationOf(title, lines),
    });
    for (const e of flow.edges) {
      if (e.from !== n.id || !isReturn(e)) continue;
      const to = byId.get(e.to);
      if (to) scenes.push(returnScene(e, n, to));
    }
  }

  const ends = endLines.map((s) => s.trim()).filter(Boolean);
  if (ends.length) {
    const rest = ends.slice(1, 4).map((text) => ({ label: "ほかに", text, tone: "report" as const }));
    scenes.push({
      key: "end",
      kind: "end",
      actor: null,
      nodeId: null,
      number: null,
      lead: "最後に知らせる",
      title: ends[0],
      lines: rest,
      channels: [],
      ms: durationOf(ends[0], rest),
    });
  }
  return scenes;
}

/** 全体の長さ（秒・1倍の時）。再生のボタンの横に出す */
export function storySeconds(scenes: StoryScene[]): number {
  return Math.round(scenes.reduce((s, x) => s + x.ms, 0) / 1000);
}

/** 工程の id から、その工程の場面の位置（工程を押すとそこから） */
export function sceneIndexOfNode(scenes: StoryScene[], nodeId: string): number {
  return scenes.findIndex((s) => s.kind === "step" && s.nodeId === nodeId);
}

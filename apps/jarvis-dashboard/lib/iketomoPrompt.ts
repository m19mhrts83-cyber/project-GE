/**
 * いけともさんの原文の型に、社員の値を差し込む（2026-12-06）。AI は呼ばない。
 *
 * 型（受講者に配られたプロンプト）は公開リポに置かない。Supabase の agent_prompt_templates に置き、
 * サーバー側（/api/agent-team/prompt）で読む。ここは組み立てだけ（純粋な関数。テストあり）。
 * 原文の言い回しは変えない。差し込み口 {{…}} を社員の値で置き換え、最後に「この家の追加」を足す。
 */
import type { IketomoParts } from "./agentFlow";

export type IketomoTemplate = {
  head: string;
  flow_header: string;
  trigger: string;
  node: string;
  report: string;
  separator: string;
  actor_labels: Record<string, string>;
  tail: string;
};

const TEMPLATE_KEYS: (keyof IketomoTemplate)[] = ["head", "flow_header", "trigger", "node", "report", "separator", "tail"];

/** Supabase の body が型として使えるか。足りなければ null（呼び出し側は自作の文に戻る） */
export function parseIketomoTemplate(body: unknown): IketomoTemplate | null {
  if (!body || typeof body !== "object") return null;
  const b = body as Record<string, unknown>;
  for (const k of TEMPLATE_KEYS) if (typeof b[k] !== "string" || !(b[k] as string).length) return null;
  const labels = b.actor_labels;
  if (!labels || typeof labels !== "object") return null;
  return b as unknown as IketomoTemplate;
}

/** {{name}} を置き換える。値の無い口は空にせず、そのまま残す（抜けが目で分かるように） */
export function fillSlots(text: string, values: Record<string, string>): string {
  return text.replace(/\{\{\s*([A-Za-z0-9_]+)\s*\}\}/g, (m, k: string) => (k in values ? values[k] : m));
}

export function assembleIketomoPrompt(tpl: IketomoTemplate, parts: IketomoParts): string {
  const v = parts.vars;
  const nodes = parts.nodes.map((n) =>
    fillSlots(tpl.node, {
      number: String(n.number),
      actor_label: tpl.actor_labels[n.actor] || n.actor,
      title: n.title,
      lines: n.lines.join("\n"),
    }),
  );
  const body = [
    tpl.head,
    fillSlots(tpl.flow_header, v),
    fillSlots(tpl.trigger, v),
    ...nodes,
    fillSlots(tpl.report, v),
    tpl.tail,
    parts.house.trimEnd(),
  ].join(tpl.separator);
  return body + "\n";
}

/**
 * 社員ページの「いつ動くか」「報告の流れ」（2026-12-06 松野さん）。
 * agentTeam.json の ops から作る。画面と同じ物をテストでも使えるよう、型だけを読む純粋な関数にしている。
 */
import type { AgentTeamAgent, TriggerKindMeta } from "./agentTeam";

// ---------------------------------------------------------------- 動く時・報告の流れ（2026-12-06 松野さん）
// 報告先は「ツール」と「チャンネル」を分けて書く。概要には先に手順（Slack で合図 → #report に…）を出す。

export type ReportRoute = {
  /** 何を報告するか（例: 完了・Ack まとめ） */
  what: string;
  /** ツール（例: Slack・Jarvis 画面） */
  tool: string;
  /** チャンネル・置き場所（例: #report・/zaim） */
  channel: string;
  /** いつ・条件などの補足（括弧の中身） */
  note: string;
  /** Slack のチャンネル id（色分け用。report／consult／ops） */
  channelId: string;
};

const TRIGGER_ICON: Record<string, string> = {
  human: "🙋",
  schedule: "⏰",
  event: "📨",
  watch: "👀",
};

function stripMd(s: string): string {
  return (s || "").replace(/\*\*/g, "").replace(/`/g, "").trim();
}

/**
 * ops.reports から、人に見せる報告の経路だけを取り出す。
 * 人向けの層には「Slack のどのチャンネルに・何を」と「人が見る画面」だけを出す。
 * ファイルの控え・Webhook・凡例の行・条件だけの行は出さない（AI 向けの層に元の表をそのまま出す）。
 */
export function reportRoutes(agent: Pick<AgentTeamAgent, "ops" | "report">): ReportRoute[] {
  const ops = agent.ops;
  const out: ReportRoute[] = [];
  const seen = new Set<string>();
  for (const r of ops?.reports || []) {
    const k = stripMd(r.kind || "");
    const dest = r.destination || "";
    if (!k || k === "ch" || (r.kind || "").trim().startsWith("`")) continue;
    if (/webhook|報告オフ/i.test(k) || /env/i.test(dest)) continue;
    const paren = dest.match(/[（(](.+)[）)]\s*$/);
    const note = paren ? stripMd(paren[1]) : "";
    const chId = (r.channels || [])[0] || "";
    const what = k.length > 24 || /^に/.test(k) ? "報告" : k;
    if (chId) {
      const key = `${chId}|${what}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ what, tool: "Slack", channel: `#${chId}`, note, channelId: chId });
    } else if (/画面|ダッシュ/.test(k)) {
      const paths = [...dest.matchAll(/`(\/[^`]+)`/g)].map((m) => m[1]);
      if (!paths.length) continue;
      out.push({ what: k, tool: "ダッシュボード", channel: paths.join("・"), note, channelId: "" });
    }
  }
  if (out.length) return out;
  // 経路の表が無い社員は、チャンネルの一覧か registry の report から（Slack 前提）
  const chans = ops?.report_channels?.length ? ops.report_channels : agent.report ? [agent.report.replace(/^#/, "")] : [];
  return chans.map((c, i) => ({
    what: i === 0 ? "主な報告" : "報告",
    tool: "Slack",
    channel: `#${c.replace(/^#/, "")}`,
    note: "",
    channelId: c.replace(/^#/, ""),
  }));
}

export type ScheduleRow = { id: string; icon: string; label: string; detail: string };

/** いつ・何のきっかけで動くか（オンの合図だけ。詳細が無ければ registry のスケジュール） */
export function scheduleRows(agent: Pick<AgentTeamAgent, "ops" | "trigger" | "schedule">, meta?: TriggerKindMeta[]): ScheduleRow[] {
  const on = (agent.ops?.trigger_kinds || []).filter((t) => t.on);
  const rows = on.map((t) => {
    const hit = (meta || []).find((k) => k.id === t.id);
    let detail = stripMd(t.detail || "");
    if (!detail && t.id === "schedule") detail = agent.schedule || "";
    return { id: t.id, icon: TRIGGER_ICON[t.id] || "•", label: hit?.label || t.id, detail: detail || "（詳しい時刻・きっかけは未記入）" };
  });
  if (rows.length) return rows;
  if (agent.trigger || agent.schedule) {
    return [{ id: "registry", icon: "⏰", label: agent.trigger || "きっかけ", detail: agent.schedule || "（未記入）" }];
  }
  return [];
}

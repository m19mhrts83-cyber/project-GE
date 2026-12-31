/**
 * KPI ボード 8枚目「質問」の期間限定の KPI（アイテム642・592）— 判断ログ・質問台帳へのつながりの実証。数え方（純関数）。
 * 元は data/askLinkProof.json（担当ごとの記録の正本。直すのは PR）。定義: docs/AIエージェントチーム/81_質問KPI_20261226.md
 * 未検証・未達は達成に数えない。例外は松野さんの了承（ok_ref）がある時だけ通す。
 */
import type { KpiSignal } from "./kpi.ts";

export type ProofState = "pass" | "fail" | "untested" | "waiting" | "exception";
export type ProofCheck = { state: ProofState; note: string; evidence?: string[]; /** 例外を松野さんが了承した記録（判断の番号・日付） */ ok_ref?: string; /** 了承の日（YYYY-MM-DD） */ ok_at?: string };
export type ProofAgent = {
  id: string;
  name: string;
  group: string;
  /** own＝自分の口でつながった／shared＝共用の口でつなぐ形を松野さんが例外として了承（①〜⑤の本人の実証は別に見る）／unknown＝鍵はあるが本人の接続は未確認／none＝自分の口が無い */
  connection: "own" | "shared" | "unknown" | "none";
  route: string;
  basis: string;
  due: string;
  checks: Record<string, ProofCheck>;
  next: { who: string; what: string }[];
};
export type ProofData = {
  id: string;
  title: string;
  as_of: string;
  due_note: string;
  scope_rule: string;
  /** 松野さんが確かめて終わりにした記録。入っていて全部達成なら、画面から外す（このファイルは消さない） */
  closed: { at: string; ref: string } | null;
  agents: ProofAgent[];
  excluded: { name: string; reason: string }[];
};

export const PROOF_CHECKS: [string, string][] = [
  ["1", "本人限定・最小権限の接続"],
  ["2", "前の答え・条件・根拠が読める"],
  ["3", "同じ質問を出し直さない"],
  ["4", "期限切れ・未回答・保留の扱い"],
  ["5", "失敗で止まる・漏えいなし"],
];

const md = (d: string) => `${Number(d.slice(5, 7))}/${Number(d.slice(8, 10))}`;

export const passed = (c: ProofCheck | undefined) => c?.state === "pass" || (c?.state === "exception" && !!c.ok_ref);

export function checkText(c: ProofCheck | undefined): { text: string; sig: KpiSignal } {
  if (!c) return { text: "未検証", sig: "none" };
  if (c.state === "pass") return { text: "合格", sig: "green" };
  if (c.state === "exception") return c.ok_ref ? { text: c.ok_at ? `例外（本人了承 ${md(c.ok_at)}）` : "例外", sig: "green" } : { text: "例外の了承待ち", sig: "yellow" };
  if (c.state === "fail") return { text: "未達", sig: "yellow" };
  return { text: c.state === "waiting" ? "未検証（口の完成待ち）" : "未検証", sig: "none" };
}

export type AgentStatus = "done" | "exception" | "unlinked" | "untested";
export const STATUS_TEXT: Record<AgentStatus, string> = { done: "達成", exception: "達成（例外あり）", unlinked: "未接続", untested: "未検証" };

export function agentStatus(a: ProofAgent): AgentStatus {
  const cs = PROOF_CHECKS.map(([k]) => a.checks[k]);
  if (cs.every(passed)) return cs.some((c) => c.state === "exception") ? "exception" : "done";
  return a.connection === "none" ? "unlinked" : "untested";
}

export type ProofView = {
  total: number;
  achieved: number;
  counts: Record<AgentStatus, number>;
  /** 済んだ項目（合格＋了承つきの例外） */
  checksPassed: number;
  /** そのうち了承つきの例外 */
  checksException: number;
  checksTotal: number;
  rows: { agent: ProofAgent; status: AgentStatus; passed: number; due: { text: string; over: boolean } }[];
  /** 全部済み。あとは松野さんの確認だけ */
  ready: boolean;
};

/** 画面に出す中身。終わった KPI（全部達成＋松野さんの確認）は null＝出さない */
export function proofView(d: ProofData, now: number): ProofView | null {
  const rows = d.agents.map((agent) => {
    const status = agentStatus(agent);
    const ok = status === "done" || status === "exception";
    return {
      agent,
      status,
      passed: PROOF_CHECKS.filter(([k]) => passed(agent.checks[k])).length,
      due: { text: md(agent.due), over: !ok && now >= Date.parse(`${agent.due}T00:00:00+09:00`) + 86_400_000 },
    };
  });
  const counts: Record<AgentStatus, number> = { done: 0, exception: 0, unlinked: 0, untested: 0 };
  for (const r of rows) counts[r.status]++;
  const achieved = counts.done + counts.exception;
  const ready = rows.length > 0 && achieved === rows.length;
  if (ready && d.closed) return null;
  return { total: rows.length, achieved, counts, checksPassed: rows.reduce((n, r) => n + r.passed, 0), checksException: d.agents.reduce((n, a) => n + PROOF_CHECKS.filter(([k]) => a.checks[k]?.state === "exception" && passed(a.checks[k])).length, 0), checksTotal: rows.length * PROOF_CHECKS.length, rows, ready };
}

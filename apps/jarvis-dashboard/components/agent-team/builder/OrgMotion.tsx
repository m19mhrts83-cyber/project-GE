"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { ORG_STAGES, buildOrgView, scatterOf, type OrgSkeleton, type OrgStage } from "@/lib/agentOrg";
import type { AgentTeamAgent, AgentTeamDept, OrcaBotsPayload } from "@/lib/agentTeam";
import type { AgentFlowSummary } from "@/lib/agentFlow";
import Icon from "./Icons";
import { useReducedMotion } from "./useReducedMotion";

/** 層が現れる順（ミリ秒）: 1 本人と相談役 → 2 大佐とスペシャリスト → 3 線が伸びて室と隊長 → 4 社員が集まる → 5 室ごとにまとまる */
const STEPS = [80, 750, 1450, 2350, 4000];
const LAST = STEPS.length;

/**
 * 動く組織図（2026-12-06）: 松野さん → 大佐（チーム Orca）→ 隊長（室）→ 社員 の層が順に現れ、線が伸び、室ごとにまとまる。
 * 骨組みは data/agentOrg.json（社員フォルダとボット一覧から週1で作り直す）。段階の色は registry の状態から。
 * 社員の札を押すと社員ページへ。動きを減らす設定の時は、動かさずに出来上がった形を出す。
 */
export default function OrgMotion({
  org,
  agents,
  departments,
  orcaBots,
  flowSummaries = {},
  onAdvisorTab,
  ownerName = "本人",
  compact = false,
  ledgerCounts,
  leadRole = "全体のまとめ役",
  footNote = "社員フォルダの一覧から自動で作り直します。",
  emptyLeadText = "まとめ役は未登録",
}: {
  org: OrgSkeleton;
  agents: AgentTeamAgent[];
  departments: AgentTeamDept[];
  orcaBots?: OrcaBotsPayload | null;
  flowSummaries?: Record<string, AgentFlowSummary>;
  onAdvisorTab?: (tab: string) => void;
  ownerName?: string;
  /** 幅の狭い枠に置く時（横に並べず、縦の幹に室をぶら下げる） */
  compact?: boolean;
  /** 室の台帳の数（行数・欠け）。あれば室の見出しに「台帳」を出し、押すと下の室の台帳がその室に切り替わる */
  ledgerCounts?: Record<string, { rows: number; missing: number; stopped: boolean }>;
  /** 2 段目（全体のまとめ役）の役目の言葉 */
  leadRole?: string;
  /** 下の注記（作り直しの仕組み） */
  footNote?: string;
  /** 2 段目が空の時の言葉 */
  emptyLeadText?: string;
}) {
  const reduced = useReducedMotion();
  const view = useMemo(
    () =>
      buildOrgView(
        org,
        agents,
        departments,
        orcaBots?.bots || [],
        Object.fromEntries(Object.entries(flowSummaries).map(([id, s]) => [id, s.nodes]))
      ),
    [org, agents, departments, orcaBots, flowSummaries]
  );
  const [phase, setPhase] = useState(0);
  const [filter, setFilter] = useState<OrgStage | null>(null);
  const rootRef = useRef<HTMLElement>(null);
  const timers = useRef<number[]>([]);

  const play = useCallback(() => {
    timers.current.forEach((t) => window.clearTimeout(t));
    setPhase(0);
    timers.current = STEPS.map((ms, k) => window.setTimeout(() => setPhase(k + 1), ms + 60));
  }, []);

  // 画面に入った時に1回だけ動かす。動きを減らす設定の時は、出来上がった形をすぐ出す
  useEffect(() => {
    if (reduced) {
      timers.current.forEach((t) => window.clearTimeout(t));
      setPhase(LAST);
      return;
    }
    const el = rootRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      play();
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          io.disconnect();
          play();
        }
      },
      { threshold: 0.08 }
    );
    io.observe(el);
    return () => {
      io.disconnect();
      timers.current.forEach((t) => window.clearTimeout(t));
    };
  }, [reduced, play]);

  const n = view.rooms.length;
  const total = view.rooms.reduce((s, r) => s + r.members.length, 0);
  const stages = ORG_STAGES.filter((s) => view.stageCounts[s.key] > 0 || (s.key !== "unk" && s.key !== "run"));
  const phaseCls = Array.from({ length: phase }, (_, k) => `p${k + 1}`).join(" ");

  return (
    <section
      ref={rootRef}
      className={`om ${compact ? "om-compact" : ""} ${reduced ? "" : "is-anim"} ${phaseCls}`}
      data-phase={phase}
      data-filter={filter || undefined}
      aria-label="組織図"
    >
      <div className="om-bar">
        <ul className="om-legend" aria-label="社員の段階（押すとその段階だけ目立たせる）">
          {stages.map((s) => (
            <li key={s.key}>
              <button
                type="button"
                className={`om-leg om-s-${s.key} ${filter === s.key ? "is-on" : ""}`}
                aria-pressed={filter === s.key}
                onClick={() => setFilter((f) => (f === s.key ? null : s.key))}
                title={s.plain || undefined}
              >
                <i className="om-dot" aria-hidden="true" />
                {s.word}
                <b>{view.stageCounts[s.key]}</b>
              </button>
            </li>
          ))}
        </ul>
        {reduced ? null : (
          <button type="button" className="om-replay" onClick={play}>
            <Icon name="replay" size={15} />
            もう一度動かす
          </button>
        )}
      </div>

      <div className="om-tree">
        {/* 1 段目: 本人と相談役 */}
        <div className="om-tier om-t1">
          <div className="om-node om-owner">
            <span className="om-node-ico">
              <Icon name="human" size={18} />
            </span>
            <strong>{ownerName}</strong>
            <span className="om-node-role">決める人</span>
          </div>
          {view.advisors.length ? (
            <div className="om-side">
              <span className="om-side-h">相談役</span>
              <ul>
                {view.advisors.map((a, k) => (
                  <li key={a.id} className="om-mini om-mini-advisor" style={{ ["--om-k" as string]: k } as CSSProperties} title={a.role}>
                    <strong>{a.name}</strong>
                    <span>{a.tool}</span>
                    {a.tab && onAdvisorTab ? (
                      <button type="button" className="om-mini-link" onClick={() => onAdvisorTab(a.tab)}>
                        配下を見る
                      </button>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
        <span className="om-stem om-stem1" aria-hidden="true" />

        {/* 2 段目: 大佐（チーム Orca）とスペシャリスト */}
        <div className="om-tier om-t2">
          {view.lead ? (
            <div className="om-node om-lead">
              <span className="om-code">{view.lead.code}</span>
              <strong>{view.lead.name}</strong>
              <span className="om-node-role">{leadRole}{view.lead.paused ? "（休止中）" : ""}</span>
            </div>
          ) : (
            <div className="om-node om-lead is-empty">{emptyLeadText}</div>
          )}
          {view.specialists.length ? (
            <div className="om-side">
              <span className="om-side-h">スペシャリスト</span>
              <ul>
                {view.specialists.map((b, k) => (
                  <li key={b.code} className={`om-mini om-mini-spec ${b.paused ? "is-paused" : ""}`} style={{ ["--om-k" as string]: k } as CSSProperties} title={b.area}>
                    <span className="om-code">{b.code}</span>
                    <strong>{b.name}</strong>
                    <span>
                      {b.area}
                      {b.paused ? "（休止中）" : ""}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
        <span className="om-stem om-stem2" aria-hidden="true" />

        {/* 3〜5 段目: 室と隊長 → 社員 */}
        <ol className="om-rooms" style={{ ["--om-n" as string]: n } as CSSProperties}>
          {view.rooms.map((r, i) => (
            <li
              key={r.id}
              id={compact ? undefined : `org-dept-${r.id}`}
              className={`om-room ${r.stopped ? "is-stopped" : ""} ${r.captain ? "" : "is-nolead"}`}
              style={{ ["--om-i" as string]: i, ["--om-d" as string]: Math.abs(i - (n - 1) / 2) } as CSSProperties}
            >
              <span className="om-drop" aria-hidden="true" />
              <div className="om-room-head">
                <span className="om-code">{r.id}</span>
                <strong>{r.name}</strong>
                <span className="om-room-n">{r.members.length}</span>
                {ledgerCounts?.[r.id] && !compact ? (
                  <a
                    className={`om-ledger ${ledgerCounts[r.id].missing ? "has-miss" : ""}`}
                    href={`#room-ledger-${r.id}`}
                    title="この室の台帳（設計の変更の履歴）"
                  >
                    台帳 {ledgerCounts[r.id].rows}
                    {ledgerCounts[r.id].missing ? `・欠${ledgerCounts[r.id].missing}` : ""}
                  </a>
                ) : null}
                <span className="om-cap">
                  {r.stopped
                    ? `止めている${r.movedTo ? `（役目は ${r.movedTo} へ）` : ""}`
                    : r.captain
                      ? `隊長 ${r.captain.name}${r.captain.paused ? "（休止中）" : ""}`
                      : "隊長これから"}
                </span>
              </div>
              <ul className="om-members">
                {r.members.map((m, j) => {
                  const sc = scatterOf(i, j);
                  return (
                    <li
                      key={m.id}
                      style={{ ["--om-j" as string]: j, ["--om-dx" as string]: `${sc.dx}px`, ["--om-dy" as string]: `${sc.dy}px`, ["--om-rot" as string]: `${sc.rot}deg` } as CSSProperties}
                    >
                      <Link
                        href={`/agent-team/${m.id}`}
                        className={`om-chip om-s-${m.stage}`}
                        title={`${m.id} ${m.name} — ${m.word}${m.status ? `（${m.status}）` : ""}${m.flowNodes ? `・工程 ${m.flowNodes}` : ""}`}
                      >
                        <i className="om-dot" aria-hidden="true" />
                        <span className="om-chip-id">{m.id}</span>
                        <span className="om-chip-name">{m.name}</span>
                        <span className="ab-sr">（{m.word}）</span>
                      </Link>
                    </li>
                  );
                })}
                {!r.members.length ? <li className="om-none">社員はまだいません</li> : null}
              </ul>
            </li>
          ))}
        </ol>
      </div>

      <p className="om-foot">
        {n} 室・社員 {total} 人・隊長 {view.rooms.filter((r) => r.captain).length}・スペシャリスト {view.specialists.length}・相談役 {view.advisors.length}。
        {footNote}
        {view.lastChange ? (
          <>
            {" "}
            最後の増減（{view.lastChange.date}）: {view.lastChange.line.replace(/^組織図の増減:\s*/, "")}
          </>
        ) : (
          " まだ増減の記録はありません。"
        )}
        {org.mismatch.folder_only.length ? ` フォルダはあるが登録がまだ: ${org.mismatch.folder_only.join("・")}。` : ""}
        {org.mismatch.registry_only.length ? ` 登録はあるがフォルダが無い: ${org.mismatch.registry_only.join("・")}。` : ""}
      </p>
    </section>
  );
}

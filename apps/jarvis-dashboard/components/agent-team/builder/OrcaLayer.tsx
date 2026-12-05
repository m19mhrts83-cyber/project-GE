"use client";

import { isDeptStopped, type AgentTeamAdvisor, type AgentTeamDept, type OrcaBotsPayload } from "@/lib/agentTeam";

/**
 * 組織図の一番上: Orca の層（大佐 → 室と隊長）＋スペシャリスト＋相談役。
 * データは config/orca_bots.json（orca bot list の書き出し）と config/agent_team_advisors.yaml（sync で agentTeam.json へ）。
 */
export default function OrcaLayer({
  orcaBots,
  departments,
  advisors = [],
  onAdvisorTab,
}: {
  orcaBots?: OrcaBotsPayload | null;
  departments: AgentTeamDept[];
  advisors?: AgentTeamAdvisor[];
  onAdvisorTab?: (tab: string) => void;
}) {
  const bots = orcaBots?.bots || [];
  const lead = bots.find((b) => b.kind === "team_lead");
  const specialists = bots.filter((b) => b.kind === "specialist");
  const captainOf = (room: string) => bots.find((b) => b.kind === "captain" && b.room === room);
  if (!lead && !bots.length && !advisors.length) return null;

  return (
    <section className="ab-orca" aria-label="Orca の層（大佐・隊長・スペシャリスト・相談役）">
      {advisors.length ? (
        <div className="ab-orca-row ab-orca-advisors" aria-label="相談役">
          <span className="ab-orca-label">相談役</span>
          <ul>
            {advisors.map((a) => (
              <li key={a.id} className="ab-orca-card is-advisor">
                <strong>{a.name}</strong>
                <span className="meta">（{a.tool}）</span>
                <span className="ab-orca-role">{a.role}</span>
                {a.tab && onAdvisorTab ? (
                  <button type="button" className="ab-linkbtn" onClick={() => onAdvisorTab(a.tab!)}>
                    配下を見る
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {lead ? (
        <div className="ab-orca-lead-wrap">
          <div className="ab-orca-card is-lead">
            <span className="ab-orca-code">{lead.code}</span>
            <strong>{lead.nickname || lead.name}</strong>
            <span className="ab-orca-role">束ね・Orca（室をまたぐ件・割り振り）</span>
          </div>
        </div>
      ) : null}

      <div className="ab-orca-row ab-orca-rooms" aria-label="室と隊長">
        <span className="ab-orca-label">室と隊長</span>
        <ul>
          {departments.map((d) => {
            const cap = captainOf(d.id);
            const stopped = isDeptStopped(d);
            return (
              <li key={d.id} className={`ab-orca-card is-room ${stopped ? "is-stopped" : ""} ${cap ? "" : "is-nolead"}`}>
                <a href={`#org-dept-${d.id}`}>
                  <span className="ab-orca-code">{d.id}</span>
                  <span className="ab-orca-room">{d.name}</span>
                </a>
                <span className="ab-orca-role">
                  {stopped
                    ? `停止（役目は ${d.moved_to || "000"} へ）`
                    : cap
                      ? `隊長: ${cap.nickname || cap.name}${cap.paused ? "（休止中）" : ""}`
                      : "隊長これから"}
                </span>
              </li>
            );
          })}
        </ul>
      </div>

      {specialists.length ? (
        <div className="ab-orca-row" aria-label="スペシャリスト">
          <span className="ab-orca-label">スペシャリスト</span>
          <ul>
            {specialists.map((b) => (
              <li key={b.code} className="ab-orca-card is-spec">
                <span className="ab-orca-code">{b.code}</span>
                <strong>{b.nickname || b.name}</strong>
                <span className="ab-orca-role">{b.area}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {orcaBots?.exported_at ? (
        <p className="meta ab-orca-src">
          Orca のボット一覧の書き出し: {orcaBots.exported_at.slice(0, 10)}（orca bot list → config/orca_bots.json）・相談役は config/agent_team_advisors.yaml
        </p>
      ) : null}
    </section>
  );
}

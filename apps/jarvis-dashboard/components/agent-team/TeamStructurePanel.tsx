import type { AgentAutomation } from "@/lib/agentAutomation";
import type { OrcaBotsPayload } from "@/lib/agentTeam";

type Bots = OrcaBotsPayload["bots"];

/** いまのチームの分担。隊長と専任の名前はボットの書き出し（週1回）から、役割は data/agentAutomation.json から */
export default function TeamStructurePanel({
  team,
  asOf,
  bots,
  grokDepts,
  grokBots,
  grokUpdated,
}: {
  team: AgentAutomation["team"];
  asOf: string;
  bots: Bots;
  grokDepts: number;
  grokBots: number;
  grokUpdated: string;
}) {
  const active = bots.filter((b) => !b.paused);
  const groups = [
    { label: "室の隊長", note: "それぞれの室の社員を束ねる", list: active.filter((b) => b.kind === "captain") },
    { label: "専任", note: "1つの分野を深く受け持つ", list: active.filter((b) => b.kind === "specialist") },
  ];
  return (
    <section className="card aa" aria-labelledby="aa-team-title">
      <h2 id="aa-team-title">チームの構成</h2>
      <p className="meta">いまの分担（{asOf} 時点）。常駐の AI 担当は {active.length} 体です。</p>
      <ul className="aa-roles">
        {team.roles.map((r) => (
          <li key={r.role}>
            <span className="aa-role">{r.role}</span>
            <strong>{r.who}</strong>
            {r.ai ? <span className="aa-ai">{r.ai}</span> : null}
            <p>{r.does}</p>
          </li>
        ))}
      </ul>
      {groups.map((g) => (
        <div key={g.label}>
          <h3>
            {g.label} {g.list.length}体 <small>{g.note}</small>
          </h3>
          <ul className="aa-bots">
            {g.list.map((b) => (
              <li key={b.code}>
                <span className="aa-code">{b.code}</span>
                <span>
                  {b.area}
                  <small>{b.nickname}</small>
                </span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <h3>
        大事な案の協議 {team.council.members.length}者 <small>{team.council.since}</small>
      </h3>
      <ul className="aa-chips">
        {team.council.members.map((m) => (
          <li key={m}>{m}</li>
        ))}
      </ul>
      <p>{team.council.how}</p>
      <h3>Grok 側</h3>
      <p>
        {team.grok_note} 登録は {grokDepts}部・{grokBots}体（{grokUpdated} 時点）。
      </p>
      <ul className="aa-notes">
        {team.unknown.map((u) => (
          <li key={u}>{u}</li>
        ))}
      </ul>
    </section>
  );
}

import Link from "next/link";
import AgentTeamIntro from "@/components/agent-team/builder/AgentTeamIntro";
import OrgMotion from "@/components/agent-team/builder/OrgMotion";
import RoomLedgerPanel from "@/components/agent-team/RoomLedgerPanel";
import ChroniclePanel from "@/components/agent-team/ChroniclePanel";
import { ledgerCountsByRoom } from "@/lib/agentRoomLedger";
import type { AgentTeamAgent, AgentTeamDept } from "@/lib/agentTeam";
import { stripMarks } from "@/lib/agentFlowMap";
import { DEMO_LEDGER, DEMO_ORG, DEMO_OWNER, DEMO_TEAM, demoAgents, demoFlow, demoFlowSummaries } from "@/demo/demoData";
import { STATUS_PLAIN, STATUS_TONE } from "@/demo/status";
import "../agent-builder.css";

/** デモの一覧: 動く組織図と社員の札（見本チーム・架空） */
export default function DemoAgentTeamPage() {
  const agents = demoAgents();
  const summaries = demoFlowSummaries();
  return (
    <main>
      <div className="ab-scope">
        <h1>AIエージェントチーム{DEMO_TEAM.sample ? "（見本）" : ""}</h1>
        <p className="meta" style={{ marginTop: -2 }}>
          {DEMO_TEAM.departments.length} 室・社員 {agents.length} 人{DEMO_TEAM.sample ? "の架空のチーム" : ""}です。社員の札を押すと、その社員の仕事の流れ（図・再生・作るためのプロンプト）が見られます。
        </p>
        <AgentTeamIntro />
        <section className="home-section">
          <div className="home-section-head">
            <h2 style={{ fontSize: "1.08rem", margin: 0 }}>組織図（{DEMO_TEAM.departments.length}室）</h2>
          </div>
          <OrgMotion
            org={DEMO_ORG}
            agents={agents as unknown as AgentTeamAgent[]}
            departments={DEMO_TEAM.departments as unknown as AgentTeamDept[]}
            flowSummaries={summaries}
            ledgerCounts={DEMO_LEDGER ? ledgerCountsByRoom(DEMO_LEDGER) : undefined}
            ownerName={DEMO_OWNER}
            leadRole="室をまたぐ件の割り振り"
            emptyLeadText="まとめ役は未登録（いなくても動きます）"
            footNote="社員の登記簿（agents_registry.yaml）から作っています。社員を足したら python3 scripts/agent_builder_demo.py で作り直します。"
          />
        </section>
        {DEMO_LEDGER ? <RoomLedgerPanel ledger={DEMO_LEDGER} /> : null}
        <section className="home-section">
          <div className="home-section-head">
            <h2 style={{ fontSize: "1.08rem", margin: 0 }}>社員の一覧</h2>
            <span className="meta">{agents.length}人</span>
          </div>
          <ul className="demo-list ap">
            {agents.map((a) => {
              const p = demoFlow(a.id);
              const line = p?.flow.plain?.one_line || stripMarks(a.note || "");
              const tone = STATUS_TONE[a.status] || "idle";
              return (
                <li key={a.id}>
                  <Link href={`/agent-team/${a.id}`}>
                    <article className="card">
                      <div className="demo-card-top">
                        <strong>
                          <span className="ap-id">{a.id}</span> {a.name}
                        </strong>
                        <span className={`ap-status ap-status-${tone}`}>
                          <span className="ap-status-dot" aria-hidden="true" />
                          {STATUS_PLAIN[a.status] || a.status}
                        </span>
                      </div>
                      <p className="demo-card-room">
                        {a.department_id} {a.department_name}
                      </p>
                      <p className="demo-card-line">{line || "（何をする社員かの1文は未記入）"}</p>
                      <p className="demo-card-foot">{p ? `工程 ${p.flow.counts.nodes}・${p.flow.state === "confirmed" ? "本人確認済み" : "下書き"}` : "工程はまだ書いていません"}</p>
                    </article>
                  </Link>
                </li>
              );
            })}
          </ul>
        </section>
        {DEMO_LEDGER ? <ChroniclePanel ledger={DEMO_LEDGER} /> : null}
      </div>
    </main>
  );
}

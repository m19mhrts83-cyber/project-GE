import Shell from "@/components/Shell";
import { Suspense } from "react";
import AgentTeamClient from "@/components/agent-team/AgentTeamClient";
import MaturityPanel from "@/components/agent-team/MaturityPanel";
import TimelinePanel from "@/components/agent-team/TimelinePanel";
import TimeUsePanel from "@/components/agent-team/TimeUsePanel";
import WeeklyActivityPanel from "@/components/agent-team/WeeklyActivityPanel";
import WeeklyChangesPanel, { type WeeklyChangeWeek } from "@/components/agent-team/WeeklyChangesPanel";
import TeamStructurePanel from "@/components/agent-team/TeamStructurePanel";
import AutomationPanel from "@/components/agent-team/AutomationPanel";
import automationData from "@/data/agentAutomation.json";
import type { AgentAutomation } from "@/lib/agentAutomation";
import changesData from "@/data/agentTeamChanges.json";
import orgData from "@/data/agentOrg.json";
import type { OrgSkeleton } from "@/lib/agentOrg";
import ledgerData from "@/data/agentRoomLedger.json";
import type { RoomLedger } from "@/lib/agentRoomLedger";
import scheduleData from "@/data/agentTeamSchedule.json";
import syncState from "@/data/agentTeamSyncState.json";
import faces from "@/data/slackCaptainFaces.json";
import {
  daysSince,
  getAgentTeam,
  getGenres,
  getGrok,
  getGrokOrca,
  getOpsMeta,
  getPermissionsMeta,
} from "@/lib/agentTeam";
import { buildTimeline, dayOfWeekJst } from "@/lib/agentTeamSchedule";
import { getAgentFlowSummaries } from "@/lib/agentFlowData";
import Link from "next/link";
import PhoneFold from "@/components/agent-team/PhoneFold";
import "../agent-builder.css";

export const dynamic = "force-dynamic";

export default function AgentTeamPage() {
  const team = getAgentTeam();
  const grok = getGrok();
  const genres = getGenres();
  const permissionsMeta = getPermissionsMeta();
  const opsMeta = getOpsMeta();
  const automation = automationData as AgentAutomation;
  const timeline = buildTimeline(scheduleData, team, faces);
  // 古さは「中身が変わった日」と「週次で突き合わせた日」の新しい方から数える
  const checkedAt = syncState.checked_at || "";
  const freshDays = [daysSince(team.updated), daysSince(checkedAt)]
    .filter((d): d is number => d !== null)
    .reduce<number | null>((m, d) => (m === null ? d : Math.min(m, d)), null);

  return (
    <Shell active="/agent-team">
      <div className="ab-scope">
      <h1>AIエージェントチーム</h1>
      <p className="meta" style={{ marginTop: -6 }}>
        <Link href="/agent-team/setup" style={{ textDecoration: "underline" }}>
          この仕組みを自分の PC に入れるには
        </Link>
      </p>
      <section className="at-summary" aria-label="要約">
        <p className="at-summary-line">
          {team.departments.length} 室・社員 {team.agents.length} 人。最終更新 {(team.updated || "—").slice(0, 10)}
          {freshDays !== null ? `（${freshDays} 日前）` : ""}
        </p>
        <ul className="at-summary-nums" aria-label="状態別の人数">
          {(["運用確認", "運用", "製作中", "設計中", "候補", "停止"] as const).map((st) => (
            <li key={st}>
              {st}
              <strong>{team.counts[st] ?? 0}</strong>
            </li>
          ))}
        </ul>
        <nav aria-label="見出しへの飛び先">
          <ul className="at-jump">
            <li><a href="#fold-structure">チームの構成</a></li>
            <li><a href="#fold-automation">自動化の取り組み</a></li>
            <li><a href="#fold-timeuse">時間の使い方</a></li>
            <li><a href="#fold-timeline">1日の流れ</a></li>
            <li><a href="#fold-changes">今週の変化</a></li>
            <li><a href="#fold-org">組織図</a></li>
            <li><a href="#fold-list">社員一覧</a></li>
            <li><a href="#fold-chronicle">年代記</a></li>
          </ul>
        </nav>
      </section>
      <p className="ab-builder-cta">
        <a className="ab-builder-cta-btn" href="#builder">
          ▶ 社員を1体ずつ紹介する動きを見る
          <small>いけともさんの Agent Team Builder ／ 押すと下の「編成の考え方」のビルダーへ移ります</small>
        </a>
      </p>
      <PhoneFold id="fold-structure" title="チームの構成" hint="束ね役・横断点検・協議の顔ぶれ">
        <TeamStructurePanel
          team={automation.team}
          asOf={automation.as_of}
          bots={team.orca_bots?.bots ?? []}
          grokDepts={grok.departments.length}
          grokBots={grok.bots.length}
          grokUpdated={grok.updated}
        />
      </PhoneFold>
      <PhoneFold id="fold-automation" title="自動化の取り組み" hint={`自動実行 ${automation.snapshot.total}本・分野ごとの一覧`}>
        <AutomationPanel data={automation} />
      </PhoneFold>
      <PhoneFold id="fold-timeuse" title="時間の使い方" hint="聞くまでもない確認の割合">
        <TimeUsePanel />
      </PhoneFold>
      <PhoneFold id="fold-timeline" title="いま、誰が・いつ・何を自動でしているか" hint="1日の流れ">
        <TimelinePanel timeline={timeline} today={dayOfWeekJst(new Date())} />
      </PhoneFold>
      <PhoneFold id="fold-changes" title="今週の変化" hint="この1週間の動き">
        <WeeklyChangesPanel weeks={changesData.weeks as WeeklyChangeWeek[]} source={changesData.source} />
      </PhoneFold>
      <AgentTeamClient
        departments={team.departments}
        agents={team.agents}
        genres={genres}
        genreNote={team.genre_note}
        teamLead={team.team_lead}
        orcaBots={team.orca_bots}
        counts={team.counts}
        updated={team.updated}
        checkedAt={checkedAt}
        updatedDays={freshDays}
        flowforgeNote={team.flowforge_open_note}
        builderUrl={team.builder.url}
        builderTitle={team.builder.title}
        grok={grok}
        grokOrca={getGrokOrca()}
        permissionsMeta={permissionsMeta}
        permissionsUpdated={team.permissions_updated}
        opsMeta={opsMeta}
        maturity={
          <Suspense fallback={<p className="meta">成熟度を読み込み中…</p>}>
            <MaturityPanel />
          </Suspense>
        }
        flowSummaries={getAgentFlowSummaries()}
        org={orgData as OrgSkeleton}
        ledger={ledgerData as RoomLedger}
        activityCount={team.agents.filter((a) => a.status === "運用確認" || a.status === "運用" || a.status === "製作中" || a.status === "設計中").length}
        activity={
          <Suspense fallback={<p className="meta">週次稼働を読み込み中…</p>}>
            <WeeklyActivityPanel />
          </Suspense>
        }
      />
      </div>
    </Shell>
  );
}

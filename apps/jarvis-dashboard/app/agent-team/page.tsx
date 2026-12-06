import Shell from "@/components/Shell";
import { Suspense } from "react";
import AgentTeamClient from "@/components/agent-team/AgentTeamClient";
import MaturityPanel from "@/components/agent-team/MaturityPanel";
import TimelinePanel from "@/components/agent-team/TimelinePanel";
import TimeUsePanel from "@/components/agent-team/TimeUsePanel";
import WeeklyActivityPanel from "@/components/agent-team/WeeklyActivityPanel";
import WeeklyChangesPanel, { type WeeklyChangeWeek } from "@/components/agent-team/WeeklyChangesPanel";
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
import "../agent-builder.css";

export const dynamic = "force-dynamic";

export default function AgentTeamPage() {
  const team = getAgentTeam();
  const grok = getGrok();
  const genres = getGenres();
  const permissionsMeta = getPermissionsMeta();
  const opsMeta = getOpsMeta();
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
      <p className="ab-builder-cta">
        <a className="ab-builder-cta-btn" href="#builder">
          ▶ 社員を1体ずつ紹介する動きを見る
          <small>いけともさんの Agent Team Builder ／ 押すと下の「編成の考え方」のビルダーへ移ります</small>
        </a>
      </p>
      <TimeUsePanel />
      <TimelinePanel timeline={timeline} today={dayOfWeekJst(new Date())} />
      <WeeklyChangesPanel weeks={changesData.weeks as WeeklyChangeWeek[]} source={changesData.source} />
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

import Shell from "@/components/Shell";
import { Suspense } from "react";
import AgentTeamClient from "@/components/agent-team/AgentTeamClient";
import MaturityPanel from "@/components/agent-team/MaturityPanel";
import TimelinePanel from "@/components/agent-team/TimelinePanel";
import TimeUsePanel from "@/components/agent-team/TimeUsePanel";
import WeeklyActivityPanel from "@/components/agent-team/WeeklyActivityPanel";
import scheduleData from "@/data/agentTeamSchedule.json";
import faces from "@/data/slackCaptainFaces.json";
import {
  getAgentTeam,
  getGenres,
  getGrok,
  getGrokOrca,
  getOpsMeta,
  getPermissionsMeta,
} from "@/lib/agentTeam";
import { buildTimeline, dayOfWeekJst } from "@/lib/agentTeamSchedule";

export const dynamic = "force-dynamic";

export default function AgentTeamPage() {
  const team = getAgentTeam();
  const grok = getGrok();
  const genres = getGenres();
  const permissionsMeta = getPermissionsMeta();
  const opsMeta = getOpsMeta();
  const timeline = buildTimeline(scheduleData, team, faces);

  return (
    <Shell active="/agent-team">
      <h1>AIエージェントチーム</h1>
      <TimeUsePanel />
      <TimelinePanel timeline={timeline} today={dayOfWeekJst(new Date())} />
      <AgentTeamClient
        departments={team.departments}
        agents={team.agents}
        genres={genres}
        genreNote={team.genre_note}
        teamLead={team.team_lead}
        counts={team.counts}
        updated={team.updated}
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
        activityCount={team.agents.filter((a) => a.status === "運用確認" || a.status === "運用" || a.status === "設計中").length}
        activity={
          <Suspense fallback={<p className="meta">週次稼働を読み込み中…</p>}>
            <WeeklyActivityPanel />
          </Suspense>
        }
      />
    </Shell>
  );
}

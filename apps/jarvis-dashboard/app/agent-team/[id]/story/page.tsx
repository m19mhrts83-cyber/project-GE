import Link from "next/link";
import { notFound } from "next/navigation";
import FlowStory from "@/components/agent-team/builder/FlowStory";
import { getAgentFlow } from "@/lib/agentFlowData";
import { reportRoutes, scheduleRows } from "@/lib/agentRunSummary";
import { getAgentById, getAgentTeam, getOpsMeta } from "@/lib/agentTeam";
import "../../../agent-builder.css";

/**
 * 流れの再生だけのページ（2026-12-06）。講座での紹介と、動画の書き出し（scripts/record_flow_story.mjs）に使う。
 * ?auto=1 で開いたらすぐ再生、?rec=1 で操作のボタンを隠す（録画用）、?speed=0.5|2 で速さ。中身は社員ページの「流れを再生」と同じ部品。
 */
export function generateStaticParams() {
  return getAgentTeam().agents.map((a) => ({ id: a.id }));
}

export default async function AgentStoryPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ auto?: string; rec?: string; speed?: string }>;
}) {
  const { id } = await params;
  const { auto, rec, speed } = await searchParams;
  const agent = getAgentById(id);
  const payload = getAgentFlow(id);
  if (!agent || !payload) notFound();
  const plain = payload.flow.plain;
  const routes = reportRoutes(agent);
  const startLines = plain?.when?.length
    ? plain.when
    : scheduleRows(agent, getOpsMeta().trigger_kinds)
        .map((r) => r.label || r.detail)
        .filter(Boolean);
  const endLines = plain?.outputs?.length ? plain.outputs : routes.map((r) => `${r.tool} ${r.channel} へ（${r.what}）`);

  return (
    <main className="fs-page ab-scope" data-rec={rec === "1" ? "1" : "0"}>
      <FlowStory
        flow={payload.flow}
        nodeChannels={payload.node_channels}
        startLines={startLines}
        endLines={endLines}
        ownerLabel="松野さん"
        agentLabel={`${agent.id} ${agent.name}`}
        theater
        autoPlay={auto === "1"}
        initialSpeed={speed === "0.5" ? 0.5 : speed === "2" ? 2 : 1}
      />
      <p className="fs-page-back">
        <Link href={`/agent-team/${agent.id}`}>
          {agent.id} {agent.name} のページへ戻る
        </Link>
      </p>
    </main>
  );
}

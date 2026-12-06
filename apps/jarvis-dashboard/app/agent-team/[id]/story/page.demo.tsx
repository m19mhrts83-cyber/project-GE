import Link from "next/link";
import { notFound } from "next/navigation";
import FlowStory from "@/components/agent-team/builder/FlowStory";
import { DEMO_OWNER, demoAgent, demoAgents, demoFlow, demoRoutes, demoWhen } from "@/demo/demoData";
import "../../../agent-builder.css";

/** 流れの再生だけ（デモ）。?auto=1 ですぐ再生、?rec=1 で操作を隠す、?speed=0.5|2 */
export function generateStaticParams() {
  return demoAgents()
    .filter((a) => demoFlow(a.id))
    .map((a) => ({ id: a.id }));
}

export default async function DemoStoryPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ auto?: string; rec?: string; speed?: string }>;
}) {
  const { id } = await params;
  const { auto, rec, speed } = await searchParams;
  const agent = demoAgent(id);
  const payload = demoFlow(id);
  if (!agent || !payload) notFound();
  const plain = payload.flow.plain;
  const endLines = plain?.outputs?.length ? plain.outputs : demoRoutes(agent).map((r) => `${r.tool} ${r.channel} へ（${r.what}）`);
  return (
    <main className="fs-page ab-scope" data-rec={rec === "1" ? "1" : "0"}>
      <FlowStory
        flow={payload.flow}
        nodeChannels={payload.node_channels}
        startLines={demoWhen(agent, payload)}
        endLines={endLines}
        ownerLabel={DEMO_OWNER}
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

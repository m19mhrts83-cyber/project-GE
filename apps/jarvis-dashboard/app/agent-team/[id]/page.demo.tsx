import Link from "next/link";
import { notFound } from "next/navigation";
import { AgentFlowDetail, AgentFlowHuman } from "@/components/agent-team/builder/AgentFlowSection";
import AiLayer from "@/components/agent-team/builder/AiLayer";
import FlowStory from "@/components/agent-team/builder/FlowStory";
import StoryReplayCta from "@/components/agent-team/builder/StoryReplayCta";
import Icon, { ACTOR_ICON_NAME } from "@/components/agent-team/builder/Icons";
import { ACTOR_CLASS, plainTitle } from "@/lib/agentFlow";
import { pageStats, stripMarks } from "@/lib/agentFlowMap";
import { DEMO_OWNER, demoAgent, demoAgents, demoFlow, demoRoutes, demoWhen } from "@/demo/demoData";
import { ACTOR_WORD, IMPL_TONE, STATUS_PLAIN, STATUS_TONE } from "@/demo/status";
import StageMap from "@/components/agent-team/builder/StageMap";
import "../../agent-builder.css";

/**
 * デモの社員ページ（見本チーム・架空）。本番の app/agent-team/[id]/page.tsx と同じ部品・同じ並び。
 * 本番だけの物（登記簿の詳細・Grok 対応・権限・FlowForge・いけともさんの原文の型）は出さない。
 */
export function generateStaticParams() {
  return demoAgents().map((a) => ({ id: a.id }));
}

export default async function DemoAgentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const agent = demoAgent(id);
  if (!agent) notFound();
  const owner = DEMO_OWNER;
  const flowPayload = demoFlow(id);
  const plain = flowPayload?.flow.plain;
  const routes = demoRoutes(agent);
  const when = demoWhen(agent, flowPayload);
  const humanNodes = flowPayload ? flowPayload.flow.nodes.filter((n) => n.actor === "人") : [];
  const judges: { text: string; nodeId?: string; number?: number }[] = plain?.owner_judges?.length
    ? plain.owner_judges.map((text) => ({ text }))
    : humanNodes.map((n) => ({ text: plainTitle(n), nodeId: n.id, number: n.number }));
  const actorCounts = flowPayload
    ? (["人", "AI", "プログラム", "外部サービス", "未確認"] as const)
        .map((a) => ({ a, n: flowPayload.flow.nodes.filter((x) => x.actor === a).length }))
        .filter((x) => x.n)
    : [];
  const aiCount = actorCounts.find((x) => x.a === "AI")?.n || 0;
  const stats = flowPayload ? pageStats(flowPayload.flow) : null;
  const oneLine = plain?.one_line || stripMarks(agent.note || "");
  const statusTone = STATUS_TONE[agent.status] || "idle";
  const storyEnd = plain?.outputs?.length ? plain.outputs : routes.map((r) => `${r.tool} ${r.channel} へ（${r.what}）`);
  const showReplay = !!flowPayload && (agent.status === "運用確認" || agent.status === "運用");
  const startLabel = [agent.trigger, agent.schedule].filter(Boolean).join("・");

  return (
    <main>
      <div className="ab-scope ap">
        <nav className="ap-crumb" aria-label="現在地">
          <Link href="/agent-team">AIエージェントチーム</Link>
          <span aria-hidden="true">/</span>
          <span>
            {agent.department_id} {agent.department_name}
          </span>
        </nav>

        <header className="ap-head">
          <div className="ap-head-title">
            <h1>
              <span className="ap-id">{agent.id}</span>
              {agent.name}
            </h1>
            <span className={`ap-status ap-status-${statusTone}`} title={`登録の状態: ${agent.status}`}>
              <span className="ap-status-dot" aria-hidden="true" />
              {agent.status}
              {STATUS_PLAIN[agent.status] ? <span className="ap-status-raw">{STATUS_PLAIN[agent.status]}</span> : null}
            </span>
          </div>
          <p className="ap-oneline">{oneLine || "（何をする社員かの1文は未記入）"}</p>
          <StageMap status={agent.status} progress={stats?.progress} />
          {stats ? (
            <dl className="ap-kpis" aria-label="今の状態">
              <div className="ap-kpi ap-kpi-wide">
                <dt>出来具合</dt>
                <dd>
                  <span className="ap-bar" role="img" aria-label={stats.impl.map((x) => `${x.label} ${x.n}`).join("、")}>
                    {stats.impl.map((x) => (
                      <span key={x.key} className={`ap-bar-seg ap-impl-${IMPL_TONE[x.key] || "unk"}`} style={{ flexGrow: x.n }} />
                    ))}
                  </span>
                  <span className="ap-bar-legend">
                    {stats.impl.map((x) => (
                      <span key={x.key}>
                        <i className={`ap-dot ap-impl-${IMPL_TONE[x.key] || "unk"}`} aria-hidden="true" />
                        {x.label} <b>{x.n}</b>
                      </span>
                    ))}
                    <span className="ap-bar-total">／全 {stats.nodes} 工程</span>
                  </span>
                </dd>
              </div>
              <div className="ap-kpi">
                <dt>{owner}が決める所</dt>
                <dd>
                  <b className="ap-num">{judges.length}</b>
                  <a href="#ap-judge">見る</a>
                </dd>
              </div>
              <div className="ap-kpi">
                <dt>まだ確かめていない所</dt>
                <dd>
                  <b className={`ap-num${stats.unconfirmed ? " is-warn" : ""}`}>{stats.unconfirmed}</b>
                  {stats.unconfirmed ? <a href="#ai-unconfirmed">見る</a> : null}
                </dd>
              </div>
              <div className="ap-kpi">
                <dt>最後に見直した日</dt>
                <dd>
                  <b className="ap-date">{stats.lastReviewed || "—"}</b>
                  <span className="ap-kpi-sub">{stats.state === "confirmed" ? "本人確認済み" : "下書き"}</span>
                </dd>
              </div>
            </dl>
          ) : (
            <p className="ap-noflow">
              この社員は、まだ工程（仕事の流れ）を書いていません。会話で flow.json を起こすと、ここに図・流れの再生・作るためのプロンプトが出ます。
            </p>
          )}
        </header>

        {showReplay ? <StoryReplayCta stageWord={agent.status} /> : null}

        <section className="card ap-brief" aria-label="この社員の動き">
          <dl className="ap-facts">
            <div className="ap-fact">
              <dt>
                <Icon name="clock" /> いつ動く
              </dt>
              <dd>
                {when.length ? (
                  <ul className="ap-list">
                    {when.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                ) : (
                  <span className="ap-empty">まだ書いていません</span>
                )}
              </dd>
            </div>
            <div className="ap-fact">
              <dt>
                <Icon name="eye" /> 何を見る
              </dt>
              <dd>
                {plain?.looks_at?.length ? (
                  <ul className="ap-list">
                    {plain.looks_at.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                ) : (
                  <span className="ap-empty">まだ書いていません</span>
                )}
              </dd>
            </div>
            <div className="ap-fact">
              <dt>
                <Icon name="megaphone" /> 何を出す・どこへ知らせる
              </dt>
              <dd>
                {plain?.outputs?.length ? (
                  <ul className="ap-list">
                    {plain.outputs.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                ) : null}
                {routes.length ? (
                  <ul className="ap-routes" aria-label="知らせる先（ツールとチャンネル）">
                    {routes.map((r, k) => (
                      <li key={`${r.channel}-${k}`}>
                        <span className="ap-route-tool">{r.tool}</span>
                        <span className={r.channelId ? `ab-ch ab-ch-${r.channelId}` : "ap-route-place"}>{r.channel}</span>
                        {plain?.outputs?.length ? null : <span className="ap-route-what">{r.what}</span>}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <span className="ap-empty">報告先はまだ書いていません</span>
                )}
              </dd>
            </div>
          </dl>
          <div className="ap-judge" id="ap-judge">
            <h2>
              <Icon name="decide" /> {owner}が決める所
            </h2>
            {judges.length ? (
              <ul className="ap-list">
                {judges.map((j) => (
                  <li key={j.text + (j.nodeId || "")}>
                    {j.nodeId ? (
                      <a href={`#fm-${j.nodeId}`}>
                        <span className="ap-judge-no">工程 {j.number}</span>
                        {j.text}
                      </a>
                    ) : (
                      j.text
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="ap-empty">決まった判断の場面はありません（全部決まった手順で動きます）</p>
            )}
          </div>
          {actorCounts.length ? (
            <p className="ap-split">
              <span className="ap-split-h">だれがやるか</span>
              {actorCounts.map((x) => (
                <span key={x.a} className={`ap-split-chip ab-a-${ACTOR_CLASS[x.a] || "unk"}`}>
                  <Icon name={ACTOR_ICON_NAME[x.a] || "unk"} size={14} />
                  {ACTOR_WORD[x.a] || x.a} <b>{x.n}</b>
                </span>
              ))}
              <span className="ap-split-note">
                {aiCount ? `AI を使うのは ${aiCount} 工程。ほかは決まった手順で動きます。` : "AI は使いません。決まった手順で動きます。"}
              </span>
            </p>
          ) : null}
        </section>

        {flowPayload ? (
          <FlowStory
            flow={flowPayload.flow}
            nodeChannels={flowPayload.node_channels}
            startLines={when}
            endLines={storyEnd}
            ownerLabel={owner}
            agentLabel={`${agent.id} ${agent.name}`}
          />
        ) : null}

        {flowPayload ? <AgentFlowHuman payload={flowPayload} agentName={agent.name} startLines={when} ownerLabel={owner} /> : null}

        {flowPayload ? (
          <AiLayer
            summary={
              <>
                <span className="ab-ai-h">詳細・AI 向け</span>
                <span className="meta">実装や修正に使う正確な記録（工程表・入出力・正本のファイル）</span>
              </>
            }
          >
            <nav className="ap-ai-nav" aria-label="詳細の目次">
              <a href="#ai-data">AI に渡すデータ</a>
              <a href="#ab-table-h">工程表</a>
              <a href="#ai-history">見直しの履歴</a>
            </nav>
            <AgentFlowDetail
              payload={flowPayload}
              startLabel={startLabel}
              routes={routes}
              agent={{ id: agent.id, name: agent.name, status: agent.status, path: agent.path, trigger: agent.trigger, schedule: agent.schedule }}
            />
          </AiLayer>
        ) : null}

        <p className="meta" style={{ marginTop: 24 }}>
          <Link href="/agent-team">一覧へ戻る</Link>
        </p>
      </div>
    </main>
  );
}

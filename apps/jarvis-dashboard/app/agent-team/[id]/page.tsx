import Link from "next/link";
import { notFound } from "next/navigation";
import Shell from "@/components/Shell";
import { AgentFlowDetail, AgentFlowHuman } from "@/components/agent-team/builder/AgentFlowSection";
import { getAgentFlow } from "@/lib/agentFlowData";
import { ACTOR_CLASS, plainTitle } from "@/lib/agentFlow";
import { pageStats, stripMarks } from "@/lib/agentFlowMap";
import AiLayer from "@/components/agent-team/builder/AiLayer";
import FlowStory from "@/components/agent-team/builder/FlowStory";
import StoryReplayCta from "@/components/agent-team/builder/StoryReplayCta";
import Icon, { ACTOR_ICON_NAME } from "@/components/agent-team/builder/Icons";
import { reportRoutes, scheduleRows } from "@/lib/agentRunSummary";
import "../../agent-builder.css";
import {
  flowforgeOpenUrl,
  getAgentById,
  getAgentTeam,
  getMappingsForAgent,
  mixupKindHint,
  mixupKindLabel,
  permissionLevelClass,
  reportChannelLabel,
  reportLabel,
  statusClass,
  triggerKindLabel,
  getOpsMeta,
} from "@/lib/agentTeam";

/** 状態の言い換え（上の層。2026-12-06） */
const STATUS_PLAIN: Record<string, string> = {
  候補: "まだ案",
  設計中: "作っている途中",
  運用確認: "試運転中",
  運用: "動いている",
  停止: "止めている",
};

/** 状態の色（頭の印）。動いている＝緑、試運転＝黄、作っている途中＝青、案＝灰、止めている＝赤 */
const STATUS_TONE: Record<string, string> = { 運用: "run", 運用確認: "trial", 設計中: "build", 候補: "idea", 停止: "stop" };
const IMPL_TONE: Record<string, string> = { 実装済: "done", 一部: "part", 手動: "manual", 未実装: "todo", 未確認: "unk" };
/** 主体の人向けの言い方 */
const ACTOR_WORD: Record<string, string> = { 人: "人", AI: "AI", プログラム: "決まった手順", 外部サービス: "外のサービス", 未確認: "確かめていない" };

export function generateStaticParams() {
  return getAgentTeam().agents.map((a) => ({ id: a.id }));
}

export default async function AgentTeamDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const agent = getAgentById(id);
  if (!agent) notFound();
  const team = getAgentTeam();
  const opsMeta = getOpsMeta();
  const mapping = getMappingsForAgent(id);
  const viewUrl = agent.flowforge_share_url || "";
  const primaryUrl = flowforgeOpenUrl(agent);
  const ops = agent.ops;
  // 社員ビルダー: flow.json がある社員は工程表・図・プロンプトを出す（無ければ今の表示のまま）
  const flowPayload = getAgentFlow(id);
  // 上の層（松野さんが判断するための物）: 専門用語・ファイル名・ID を出さない（2026-12-06）
  const plain = flowPayload?.flow.plain;
  const routes = reportRoutes(agent);
  const schedule = plain?.when?.length
    ? plain.when.map((w, k) => ({ id: `p${k}`, icon: "", label: "", detail: w }))
    : scheduleRows(agent, opsMeta.trigger_kinds);
  const slackRoutes = routes.filter((r) => r.tool === "Slack");
  const otherRoutes = routes.filter((r) => r.tool !== "Slack");
  const humanNodes = flowPayload ? flowPayload.flow.nodes.filter((n) => n.actor === "人") : [];
  // 判断の場面: 言い換えがあればそれ。無ければ主体が「人」の工程（番号つきで図へ飛べる）
  const judges: { text: string; nodeId?: string; number?: number }[] = plain?.owner_judges?.length
    ? plain.owner_judges.map((text) => ({ text }))
    : [
        ...humanNodes.map((n) => ({ text: plainTitle(n), nodeId: n.id, number: n.number })),
        ...(routes.some((r) => r.channelId === "consult") ? [{ text: "Slack #consult に来た相談に答える" }] : []),
      ];
  const actorCounts = flowPayload
    ? (["人", "AI", "プログラム", "外部サービス", "未確認"] as const)
        .map((a) => ({ a, n: flowPayload.flow.nodes.filter((x) => x.actor === a).length }))
        .filter((x) => x.n)
    : [];
  const aiCount = actorCounts.find((x) => x.a === "AI")?.n || 0;
  const startLabel = [agent.trigger, agent.schedule].filter(Boolean).join("・");

  const stats = flowPayload ? pageStats(flowPayload.flow) : null;
  const oneLine = plain?.one_line || stripMarks(agent.summary || agent.note || "");
  // 図のいちばん上の「きっかけ」。言い換えがあればその文、無ければ合図の種類だけ（長い元の記録は上の「いつ動く」に出ている）
  const startLines = schedule.map((r) => r.label || r.detail).filter(Boolean);
  const statusTone = STATUS_TONE[agent.status] || "idle";
  // 流れを再生: 最後の場面（知らせる先）。言い換えがあればその文、無ければ報告先の表から
  const storyEnd = plain?.outputs?.length ? plain.outputs : routes.map((r) => `${r.tool} ${r.channel} へ（${r.what}）`);
  // 人の工程の主語。このページのほかの所（「松野さんが決める所」）と同じ呼び名にそろえる
  const ownerLabel = "松野さん";
  // 仕上げの振り返り: 試運転中・動いている社員だけ、上の方に「流れを再生で振り返る」を出す
  const showReplay = !!flowPayload && (agent.status === "運用確認" || agent.status === "運用");

  return (
    <Shell active="/agent-team">
      <div className="ab-scope ap">
      <nav className="ap-crumb" aria-label="現在地">
        <Link href="/agent-team">AIエージェントチーム</Link>
        <span aria-hidden="true">/</span>
        {agent.genre_name ? (
          <>
            <Link href={`/agent-team#genre-${agent.genre_id}`}>{agent.genre_name}</Link>
            <span aria-hidden="true">/</span>
          </>
        ) : null}
        <span>
          {agent.department_id} {agent.department_name}
        </span>
      </nav>

      {/* 頭: 名前・状態・1文。ここだけ読めば「何をする社員で、今どの段階か」が分かる */}
      <header className="ap-head">
        <div className="ap-head-title">
          <h1>
            <span className="ap-id">{agent.id}</span>
            {agent.name}
          </h1>
          <span className={`ap-status ap-status-${statusTone}`} title={`登録の状態: ${agent.status}`}>
            <span className="ap-status-dot" aria-hidden="true" />
            {STATUS_PLAIN[agent.status] || agent.status}
            <span className="ap-status-raw">{agent.status}</span>
          </span>
        </div>
        <p className="ap-oneline">{oneLine || "（何をする社員かの1文は未記入）"}</p>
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
              <dt>松野さんが決める所</dt>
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
          <p className="ap-noflow">この社員は、まだ工程（仕事の流れ）を書いていません。下の「詳細・AI 向け」に今ある記録があります。</p>
        )}
      </header>

      {showReplay ? <StoryReplayCta stageWord={STATUS_PLAIN[agent.status] || agent.status} /> : null}

      {/* 上の層: 松野さんが判断するための物（専門用語・ファイル名・ID を出さない） */}
      <section className="card ap-brief" aria-label="この社員の動き">
        {flowPayload && !plain ? (
          <p className="ap-raw-note">やさしい言い換えはまだ書いていません。下の3つは元の記録のまま出しています。</p>
        ) : null}
        <dl className="ap-facts">
          <div className="ap-fact">
            <dt>
              <Icon name="clock" /> いつ動く
            </dt>
            <dd>
              {schedule.length ? (
                <ul className="ap-list">
                  {schedule.map((r) => (
                    <li key={r.id}>
                      {r.label ? <span className="ap-tag">{r.label}</span> : null}
                      <span>{r.detail}</span>
                    </li>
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
                  {[...slackRoutes, ...otherRoutes].map((r, k) => (
                    <li key={`${r.channel}-${k}`}>
                      <span className="ap-route-tool">{r.tool}</span>
                      <span className={r.channelId ? `ab-ch ab-ch-${r.channelId}` : "ap-route-place"}>{r.channel}</span>
                      {plain?.outputs?.length ? null : (
                        <span className="ap-route-what">
                          {r.what}
                          {r.note ? <span className="ap-route-note">（{r.note}）</span> : null}
                        </span>
                      )}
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
            <Icon name="decide" /> 松野さんが決める所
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
            <p className="ap-empty">決まった判断の場面はまだ書いていません</p>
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
          startLines={startLines}
          endLines={storyEnd}
          ownerLabel={ownerLabel}
          agentLabel={`${agent.id} ${agent.name}`}
        />
      ) : null}

      {flowPayload ? <AgentFlowHuman payload={flowPayload} agentName={agent.name} startLines={startLines} ownerLabel={ownerLabel} /> : null}

      {/* 下の層: AI が読んで実装・修正に使う情報（正確さ優先） */}
      <AiLayer
        summary={
          <>
            <span className="ab-ai-h">詳細・AI 向け</span>
            <span className="meta">実装や修正に使う正確な記録（工程表・入出力・権限・正本のファイル）</span>
          </>
        }
      >
      <nav className="ap-ai-nav" aria-label="詳細の目次">
        {flowPayload ? <a href="#ai-data">AI に渡すデータ</a> : null}
        {flowPayload ? <a href="#ab-table-h">工程表</a> : null}
        {flowPayload ? <a href="#ai-history">見直しの履歴</a> : null}
        <a href="#ai-registry">登録・合図・権限</a>
      </nav>
      {flowPayload ? (
        <AgentFlowDetail
          payload={flowPayload}
          flowforgeViewUrl={viewUrl || undefined}
          startLabel={startLabel}
          routes={routes}
          agent={{ id: agent.id, name: agent.name, status: agent.status, path: agent.path, trigger: agent.trigger, schedule: agent.schedule }}
        />
      ) : null}
      <div className="at-detail-grid" id="ai-registry">
        <section className="card at-detail-card">
          <header>
            <strong>登録の中身（registry）</strong>
          </header>
          <p className="sum">{agent.summary || agent.note || "（要約なし）"}</p>
          <dl className="at-dl">
            {agent.builder_tag ? (
              <div>
                <dt>印</dt>
                <dd>{agent.builder_tag}</dd>
              </div>
            ) : null}
            <div>
              <dt>ジャンル</dt>
              <dd>{agent.genre_name || "—"}</dd>
            </div>
            <div>
              <dt>合図</dt>
              <dd>{agent.trigger || "—"}</dd>
            </div>
            <div>
              <dt>スケジュール</dt>
              <dd>{agent.schedule || "—"}</dd>
            </div>
            <div>
              <dt>報告</dt>
              <dd>{reportLabel(agent.report)}</dd>
            </div>
            <div>
              <dt>ツール</dt>
              <dd>
                {agent.tool_assigned || "—"}
                {agent.tool_fit ? `（${agent.tool_fit}）` : ""}
              </dd>
            </div>
            {agent.tool_notes ? (
              <div>
                <dt>ツールメモ</dt>
                <dd>{agent.tool_notes}</dd>
              </div>
            ) : null}
            {agent.note && agent.note !== agent.summary ? (
              <div>
                <dt>メモ</dt>
                <dd>{agent.note}</dd>
              </div>
            ) : null}
          </dl>
        </section>

        <section className="card at-detail-card">
          <header>
            <strong>Grok Bot 対応</strong>
          </header>
          {mapping ? (
            <>
              {mixupKindHint(mapping.mixup_kind) ? (
                <p className="sum" style={{ marginBottom: 12 }}>
                  {mixupKindHint(mapping.mixup_kind)}
                </p>
              ) : null}
              <dl className="at-dl">
                <div>
                  <dt>種別</dt>
                  <dd>{mixupKindLabel(mapping.mixup_kind)}</dd>
                </div>
                <div>
                  <dt>印</dt>
                  <dd>{mapping.builder_tag || "—"}</dd>
                </div>
                <div>
                  <dt>対応 Grok</dt>
                  <dd>
                    {mapping.mixup_kind === "lane"
                      ? "全Grok／比較レーン"
                      : mapping.grok_labels.join(" · ") || "—"}
                  </dd>
                </div>
                <div>
                  <dt>役割分担</dt>
                  <dd>{mapping.role_split || "—"}</dd>
                </div>
              </dl>
            </>
          ) : (
            <p className="meta">
              Grok 同型なし（Orca／Slack／Mac 本線）。「Grok との関係」の対応表にも載りません。
            </p>
          )}
          <p className="meta" style={{ marginTop: 10 }}>
            <Link href="/agent-team#map">「Grok との関係」の対応表で一覧</Link>
          </p>
        </section>

        <section className="card at-detail-card">
          <header>
            <strong>合図・報告・手順</strong>
          </header>
          {ops ? (
            <>
              <p className="sum">{ops.when || "（具体タイミング未記入）"}</p>
              <div style={{ marginBottom: 10 }}>
                {(ops.trigger_kinds || [])
                  .filter((t) => t.on)
                  .map((t) => (
                    <span
                      key={t.id}
                      className={`at-trig at-trig-${t.id}`}
                      title={t.detail || ""}
                    >
                      {triggerKindLabel(t.id, opsMeta.trigger_kinds)}
                    </span>
                  ))}
                {!ops.trigger_kinds_on?.length ? (
                  <span className="at-perm-stub">合図未記入</span>
                ) : null}
              </div>
              <dl className="at-dl">
                <div>
                  <dt>主報告</dt>
                  <dd>{reportLabel(ops.primary_report || agent.report)}</dd>
                </div>
                <div>
                  <dt>チャンネル</dt>
                  <dd>
                    {(ops.report_channels || []).length
                      ? ops.report_channels
                          .map((c) => reportChannelLabel(c))
                          .join(" · ")
                      : "—"}
                  </dd>
                </div>
              </dl>
              {(ops.reports || []).length ? (
                <details style={{ marginTop: 10 }}>
                  <summary className="meta">報告の元の表（CLAUDE.md・{ops.reports.length} 行）</summary>
                  <ul className="at-proc-list">
                    {ops.reports.map((r, k) => (
                      <li key={`${r.kind}-${k}`}>
                        <code>{r.kind}</code> — {r.destination}
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
              {(ops.trigger_kinds || []).some((t) => t.on && t.detail) ? (
                <ul className="at-proc-list" style={{ marginTop: 10 }}>
                  {ops.trigger_kinds
                    .filter((t) => t.on)
                    .map((t) => (
                      <li key={t.id}>
                        <span className={`at-trig at-trig-${t.id}`}>
                          {triggerKindLabel(t.id, opsMeta.trigger_kinds)}
                        </span>{" "}
                        {t.detail || "—"}
                      </li>
                    ))}
                </ul>
              ) : null}
              {(ops.procedures || []).length ? (
                <ul className="at-proc-list" style={{ marginTop: 10 }}>
                  {ops.procedures.map((p) => (
                    <li key={`${p.kind}-${p.title}`}>
                      {p.url ? (
                        <a href={p.url} target="_blank" rel="noopener noreferrer">
                          {p.title}
                          {p.kind === "flowforge" ? " ↗" : ""}
                        </a>
                      ) : (
                        p.title
                      )}
                    </li>
                  ))}
                </ul>
              ) : null}
              <p className="meta" style={{ marginTop: 10 }}>
                <Link href="/agent-team#ops">「決まりごと」で一覧</Link>
              </p>
            </>
          ) : (
            <p className="meta">運用データなし（sync 後に反映）</p>
          )}
        </section>

        <section className="card at-detail-card">
          <header>
            <strong>実行権限</strong>
          </header>
          {agent.permissions ? (
            <>
              <p className="sum">{agent.permissions.can_do || "（未記入）"}</p>
              <dl className="at-dl">
                <div>
                  <dt>サイト／ログイン</dt>
                  <dd>
                    {agent.permissions.has_site_logins ? (
                      <span className="at-perm-site">
                        {agent.permissions.site_logins_summary}
                      </span>
                    ) : (
                      "なし"
                    )}
                  </dd>
                </div>
                <div>
                  <dt>envキー（名前のみ）</dt>
                  <dd>
                    {(agent.permissions.env_keys || []).length
                      ? agent.permissions.env_keys.join(" · ")
                      : "—"}
                  </dd>
                </div>
                <div>
                  <dt>人が確かめる</dt>
                  <dd>{agent.permissions.human_gate || "—"}</dd>
                </div>
              </dl>
              {agent.permissions.methods?.length ? (
                <ul className="at-perm-methods" style={{ marginTop: 12 }}>
                  {agent.permissions.methods.map((m) => (
                    <li key={m.name}>
                      <span className={permissionLevelClass(m.level)}>
                        {m.level || "—"}
                      </span>{" "}
                      {m.name}
                      {m.detail ? (
                        <span className="meta"> — {m.detail}</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="meta" style={{ marginTop: 8 }}>
                  CLAUDE.md「## 3. 実行権限」が未記入です。
                </p>
              )}
              {agent.permissions.has_site_logins ? (
                <ul className="at-perm-site-list">
                  {agent.permissions.site_logins.map((s) => (
                    <li key={s.service}>
                      <strong>{s.service}</strong>
                      {s.access ? ` · ${s.access}` : ""}
                      {s.note ? (
                        <span className="meta"> — {s.note}</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              ) : null}
              <p className="meta" style={{ marginTop: 10 }}>
                <Link href="/agent-team#perms">「決まりごと」の実行権限で一覧</Link>
              </p>
            </>
          ) : (
            <p className="meta">
              権限データがありません。sync 後に agentTeam.json を更新してください。
            </p>
          )}
        </section>

        {flowPayload ? null : (
        <section className="card at-detail-card">
          <header>
            <strong>作業フロー</strong>
          </header>
          {agent.flow_summary ? (
            <p className="sum">{agent.flow_summary}</p>
          ) : (
            <p className="meta">flow.md の結論行は未整備です。</p>
          )}
          <p className="at-hint" style={{ marginTop: 10 }}>
            この社員はまだ工程の正本（社員フォルダの flow.json）がありません。工程は会話で flow.json に起こし（作るのは Orca の
            Claude Code）、PR → マージでここに工程表・図・「社員を作る」が出ます。FlowForge は読むだけの保管です。
          </p>
          {viewUrl ? (
            <p style={{ marginTop: 12, display: "flex", flexWrap: "wrap", gap: 10 }}>
              <a className="at-ff-cta" href={viewUrl} target="_blank" rel="noopener noreferrer">
                FlowForge を見る（閲覧・読むだけ） ↗
              </a>
            </p>
          ) : primaryUrl ? (
            <p className="meta" style={{ marginTop: 12 }}>
              FlowForge は編集リンクだけ登録されています（閲覧リンクは未登録。編集はしない）。
            </p>
          ) : (
            <p className="meta">FlowForge のフローなし</p>
          )}
          <p className="meta" style={{ marginTop: 8 }}>
            {team.flowforge_open_note}
          </p>
        </section>
        )}
      </div>

      <p className="meta" style={{ marginTop: 24 }}>
        フォルダ: <code>{agent.path}</code>
        {" · "}
        <Link href="/agent-team">一覧へ戻る</Link>
      </p>
      </AiLayer>
      </div>
    </Shell>
  );
}

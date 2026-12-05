import Link from "next/link";
import { notFound } from "next/navigation";
import Shell from "@/components/Shell";
import { AgentFlowDetail, AgentFlowHuman } from "@/components/agent-team/builder/AgentFlowSection";
import { getAgentFlow } from "@/lib/agentFlowData";
import { ACTOR_ICON, plainTitle } from "@/lib/agentFlow";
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
    ? plain.when.map((w, k) => ({ id: `p${k}`, icon: "⏰", label: "", detail: w }))
    : scheduleRows(agent, opsMeta.trigger_kinds);
  const slackRoutes = routes.filter((r) => r.tool === "Slack");
  const otherRoutes = routes.filter((r) => r.tool !== "Slack");
  const humanNodes = flowPayload ? flowPayload.flow.nodes.filter((n) => n.actor === "人") : [];
  const judges = plain?.owner_judges?.length
    ? plain.owner_judges
    : Array.from(
        new Set([
          ...humanNodes.map((n) => plainTitle(n)),
          ...(routes.some((r) => r.channelId === "consult") ? ["Slack #consult に来た相談に答える"] : []),
        ])
      );
  const actorCounts = flowPayload
    ? (["人", "AI", "プログラム", "外部サービス", "未確認"] as const)
        .map((a) => ({ a, n: flowPayload.flow.nodes.filter((x) => x.actor === a).length }))
        .filter((x) => x.n)
    : [];
  const aiCount = actorCounts.find((x) => x.a === "AI")?.n || 0;
  const startLabel = [agent.trigger, agent.schedule].filter(Boolean).join("・");

  return (
    <Shell active="/agent-team">
      <div className="ab-scope">
      <p className="meta" style={{ marginBottom: 8 }}>
        <Link href="/agent-team">← AIエージェントチーム</Link>
        {agent.genre_name ? (
          <>
            {" · "}
            <Link href={`/agent-team#genre-${agent.genre_id}`}>
              {agent.genre_name}
            </Link>
          </>
        ) : null}
        {" · "}
        {agent.department_id} {agent.department_name}
      </p>
      <h1>
        {agent.id} {agent.name}{" "}
        <span className={statusClass(agent.status)} title={STATUS_PLAIN[agent.status] || ""}>
          {agent.status_icon} {agent.status}
          {STATUS_PLAIN[agent.status] ? `（${STATUS_PLAIN[agent.status]}）` : ""}
        </span>
      </h1>

      {/* 上の層: 松野さんが判断するための物 */}
      <section className="card ab-human" aria-label="この社員の要点">
        <p className="ab-oneline">{plain?.one_line || agent.summary || agent.note || "（何をする社員かの1文は未記入）"}</p>
        <div className="ab-h-grid">
          <div className="ab-h-box">
            <h2 className="ab-h-h">⏰ いつ動く</h2>
            {schedule.length ? (
              <ul className="ab-h-list">
                {schedule.map((r) => (
                  <li key={r.id}>
                    {r.label ? (
                      <span className={`ab-h-trig ab-h-trig-${r.id}`}>
                        {r.icon} {r.label}
                      </span>
                    ) : null}
                    <span>{r.detail}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="meta">まだ書いていません</p>
            )}
          </div>
          <div className="ab-h-box">
            <h2 className="ab-h-h">👀 何を見る</h2>
            {plain?.looks_at?.length ? (
              <ul className="ab-h-list">
                {plain.looks_at.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            ) : (
              <p className="meta">まだ書いていません（下の「詳細・AI 向け」の工程表にあります）</p>
            )}
          </div>
          <div className="ab-h-box ab-h-box-out">
            <h2 className="ab-h-h">📣 何を出す・どこへ知らせる</h2>
            {plain?.outputs?.length ? (
              <ul className="ab-h-list">
                {plain.outputs.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            ) : null}
            {slackRoutes.length ? (
              <p className="ab-route-line" aria-label="報告の手順">
                <span className="ab-route-tool">Slack で知らせる</span>
                <span aria-hidden="true"> → </span>
                {slackRoutes.map((r, k) => (
                  <span key={`${r.channel}-${k}`}>
                    {k ? "・" : ""}
                    <span className={`ab-ch ab-ch-${r.channelId}`}>{r.channel}</span> に{r.what}
                  </span>
                ))}
              </p>
            ) : null}
            {routes.length ? (
              <table className="ab-route-table">
                <thead>
                  <tr>
                    <th scope="col">ツール</th>
                    <th scope="col">チャンネル・画面</th>
                    <th scope="col">何を</th>
                  </tr>
                </thead>
                <tbody>
                  {[...slackRoutes, ...otherRoutes].map((r, k) => (
                    <tr key={`${r.channel}-${k}`}>
                      <td>{r.tool}</td>
                      <td>
                        <span className={r.channelId ? `ab-ch ab-ch-${r.channelId}` : ""}>{r.channel}</span>
                      </td>
                      <td>
                        {r.what}
                        {r.note ? <span className="meta">（{r.note}）</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="meta">報告先はまだ書いていません</p>
            )}
          </div>
        </div>
        <div className="ab-h-judge">
          <h2 className="ab-h-h">🙋 松野さんが判断する所</h2>
          {judges.length ? (
            <ul className="ab-h-list">
              {judges.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          ) : (
            <p className="meta">決まった判断の場面はまだ書いていません</p>
          )}
        </div>
        {actorCounts.length ? (
          <p className="ab-h-split">
            <span className="ab-h-split-h">人と AI の分担</span>
            {actorCounts.map((x) => (
              <span key={x.a} className="ab-h-split-chip">
                {ACTOR_ICON[x.a]} {x.a} {x.n}
              </span>
            ))}
            <span className="ab-h-split-note">
              {aiCount
                ? `AI を使うのは ${aiCount} 工程（図の 🤖）。ほかは決まった手順で動きます。`
                : "AI は使いません。決まった手順（プログラム）で動きます。"}
            </span>
          </p>
        ) : null}
      </section>

      {flowPayload ? <AgentFlowHuman payload={flowPayload} agentName={agent.name} /> : null}

      {/* 下の層: AI が読んで実装・修正に使う情報（正確さ優先） */}
      <details className="ab-ai-layer">
        <summary>
          <span className="ab-ai-h">詳細・AI 向け</span>
          <span className="meta">工程表・入出力・使う道具・権限・正本のファイル（実装や修正に使う）</span>
        </summary>
      {flowPayload ? (
        <AgentFlowDetail payload={flowPayload} flowforgeViewUrl={viewUrl || undefined} startLabel={startLabel} routes={routes} />
      ) : null}
      <div className="at-detail-grid">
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
              Grok 同型なし（Orca／Slack／Mac 本線）。対応表タブにも載りません。
            </p>
          )}
          <p className="meta" style={{ marginTop: 10 }}>
            <Link href="/agent-team">対応表タブで一覧</Link>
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
                <Link href="/agent-team">運用タブで一覧</Link>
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
                <Link href="/agent-team">実行権限タブで一覧</Link>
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
      </details>
      </div>
    </Shell>
  );
}

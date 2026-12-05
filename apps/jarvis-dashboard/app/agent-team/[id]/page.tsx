import Link from "next/link";
import { notFound } from "next/navigation";
import Shell from "@/components/Shell";
import AgentFlowSection from "@/components/agent-team/builder/AgentFlowSection";
import { getAgentFlow } from "@/lib/agentFlowData";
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
        <span className={statusClass(agent.status)}>
          {agent.status_icon} {agent.status}
        </span>{" "}
        {agent.id} {agent.name}
      </h1>
      {agent.builder_tag ? (
        <p className="meta">{agent.builder_tag}</p>
      ) : null}

      <div className="at-detail-grid">
        <section className="card at-detail-card">
          <header>
            <strong>概要</strong>
          </header>
          <p className="sum">{agent.summary || agent.note || "（要約なし）"}</p>
          <dl className="at-dl">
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

      {flowPayload ? (
        <AgentFlowSection payload={flowPayload} agentName={agent.name} flowforgeViewUrl={viewUrl || undefined} />
      ) : null}

      <p className="meta" style={{ marginTop: 24 }}>
        フォルダ: <code>{agent.path}</code>
        {" · "}
        <Link href="/agent-team">一覧へ戻る</Link>
      </p>
      </div>
    </Shell>
  );
}

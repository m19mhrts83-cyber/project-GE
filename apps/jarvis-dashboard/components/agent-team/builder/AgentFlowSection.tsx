"use client";

import { useEffect, useMemo, useState } from "react";
import {
  ACTOR_CLASS,
  ACTOR_ICON,
  ACTOR_KIND,
  FLOW_REFLECT_NOTE,
  plainTitle,
  type AgentFlowPayload,
  type FlowNode,
} from "@/lib/agentFlow";
import CopyButton from "./CopyButton";
import FlowDiagram from "./FlowDiagram";
import FlowPlayer from "./FlowPlayer";

const FOLD_OVER = 30; // 30工程を超えたら、最初のレーン以外は畳んでおく

const FIELDS: [keyof FlowNode, string][] = [
  ["trigger", "きっかけ"],
  ["input", "入力"],
  ["process", "やる事"],
  ["output", "出力・保存先"],
  ["screen", "画面の反映先"],
  ["report", "報告"],
  ["success", "うまくいった"],
  ["partial", "一部だけ"],
  ["failure", "だめだった時"],
  ["decision", "人が確かめる事"],
  ["evidence", "根拠"],
];

function implClass(k: string) {
  return { 実装済: "done", 一部: "part", 手動: "manual", 未実装: "todo", 未確認: "unk" }[k] || "unk";
}

function ChannelChips({ channels }: { channels?: string[] }) {
  if (!channels?.length) return null;
  return (
    <span className="ab-chs">
      {channels.map((c) => (
        <span key={c} className={`ab-ch ab-ch-${c}`} title={c === "slack" ? "Slack（チャンネル未記入）" : `Slack #${c}`}>
          📣 {c === "slack" ? "Slack" : `#${c}`}
        </span>
      ))}
    </span>
  );
}

function NodeCard({
  node,
  fixPrompt,
  playing,
  channels,
}: {
  node: FlowNode;
  fixPrompt?: string;
  playing: boolean;
  channels?: string[];
}) {
  return (
    <li className={`ab-node ab-a-${ACTOR_CLASS[node.actor] || "unk"} ${playing ? "is-playing" : ""}`} id={`step-${node.id}`}>
      <details open={playing || undefined}>
        <summary>
          <span className="ab-node-no">{node.number}</span>
          <span className="ab-chip" title={node.actor} aria-label={`主体 ${node.actor}`}>
            {ACTOR_ICON[node.actor] || "❔"}
          </span>
          <span className="ab-node-title">
            <span className="ab-node-kind">{ACTOR_KIND[node.actor] || node.actor}：</span>
            {node.title}
            <ChannelChips channels={channels} />
          </span>
          <span className={`ab-impl ab-impl-${implClass(node.implementation)}`}>{node.implementation}</span>
        </summary>
        <div className="ab-node-body">
          <p className="meta">
            実行者・道具: {node.executor}　／　実行時に AI:{" "}
            {node.runtime_ai === true ? "呼ぶ" : node.runtime_ai === false ? "呼ばない" : "未確認"}　／　ID {node.source_id}
          </p>
          <dl className="ab-dl">
            {FIELDS.map(([k, label]) => {
              const v = String(node[k] ?? "");
              return (
                <div key={k} className={v === "未記入" ? "is-blank" : ""}>
                  <dt>{label}</dt>
                  <dd>{v}</dd>
                </div>
              );
            })}
            <div>
              <dt>状態</dt>
              <dd>
                実装: {node.implementation_raw}　／　確認: {node.confirmed}　／　実行: {node.run_state}
              </dd>
            </div>
          </dl>
          {fixPrompt ? (
            <p className="ab-node-fix">
              <CopyButton text={fixPrompt} label="この工程を直す（依頼文をコピー）" />
            </p>
          ) : null}
        </div>
      </details>
    </li>
  );
}

/** ①図を見る → ②直す → ③プロンプトを出す（人向けの層・図のすぐ下にプロンプト） */
export function AgentFlowHuman({ payload, agentName }: { payload: AgentFlowPayload; agentName: string }) {
  const { flow, prompts, mode } = payload;
  const c = flow.counts;
  const [promptKind, setPromptKind] = useState<"own" | "share">("own");
  const [showPrompt, setShowPrompt] = useState(false);
  const [promptLane, setPromptLane] = useState("");
  const [fixId, setFixId] = useState(flow.nodes[0]?.id || "");

  const byLane = useMemo(() => {
    const m = new Map<string, FlowNode[]>();
    for (const n of flow.nodes) m.set(n.lane, [...(m.get(n.lane) || []), n]);
    return m;
  }, [flow.nodes]);

  const buildLabel = mode === "new" ? "社員を作るプロンプトを出す" : "具体化するプロンプトを出す（既存のため差分だけ）";
  const unconfirmedCount = flow.unconfirmed.length + c.actor_unconfirmed;
  const laneKeys = prompts?.lanes ? Object.keys(prompts.lanes) : [];
  const lanePrompt = promptLane && prompts?.lanes ? prompts.lanes[promptLane] : "";
  const promptText = prompts ? lanePrompt || prompts[promptKind] : "";
  const fixPrompt = payload.node_fix_prompts[fixId] || "";

  return (
    <section className="card ab-flow ab-steps" aria-labelledby="ab-flow-h">
      <header className="ab-flow-head">
        <h2 id="ab-flow-h">流れを見て、直して、プロンプトを出す</h2>
        <span className={`ab-state ab-state-${flow.state}`}>{flow.state === "confirmed" ? "本人確認済み" : "下書き"}</span>
      </header>
      <ol className="ab-stepper" aria-label="進め方">
        <li><a href="#ab-step-1"><b>1</b>図を見る</a></li>
        <li aria-hidden="true">→</li>
        <li><a href="#ab-step-2"><b>2</b>直す</a></li>
        <li aria-hidden="true">→</li>
        <li><a href="#ab-step-3"><b>3</b>プロンプトを出す</a></li>
      </ol>

      <div className="ab-step" id="ab-step-1">
        <h3 className="ab-step-h"><b>1</b>図を見る</h3>
        <FlowDiagram normal={payload.mermaid.normal} all={payload.mermaid.all} plain={payload.mermaid.plain} />
      </div>

      <div className="ab-step" id="ab-step-2">
        <h3 className="ab-step-h"><b>2</b>直す（図を見ながら）</h3>
        <p className="ab-step-lead">直したい工程を選んで依頼文をコピー → Claude Code に貼り、話して直します。直した結果は図に戻って確かめます。</p>
        {flow.nodes.length ? (
          <div className="ab-fix-row">
            <label className="ab-fix-pick">
              <span className="ab-sr">直す工程</span>
              <select value={fixId} onChange={(e) => setFixId(e.target.value)}>
                {flow.nodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.number}. {plainTitle(n)}
                  </option>
                ))}
              </select>
            </label>
            {fixPrompt ? <CopyButton text={fixPrompt} label="この工程を直す依頼文をコピー" /> : null}
            {prompts ? <CopyButton text={prompts.review} label="全体を点検してもらう文をコピー（チャッピー）" /> : null}
          </div>
        ) : null}
        {unconfirmedCount ? <p className="ab-warn">まだ確かめていない所が {unconfirmedCount} 件あります（プロンプトにも一覧が入ります）。</p> : null}
      </div>

      <div className="ab-step" id="ab-step-3">
        <h3 className="ab-step-h"><b>3</b>プロンプトを出す（直してから）</h3>
        {prompts ? (
          <>
            <p className="ab-step-lead">図の通りで良ければ、この社員を具体化するプロンプトをコピーして Claude Code に貼ります。</p>
            <div className="ab-build">
              <CopyButton text={prompts.own} label="プロンプトをコピー" className="ab-btn-primary" />
              <button type="button" className="ab-btn" aria-expanded={showPrompt} aria-controls="ab-prompt" onClick={() => setShowPrompt((v) => !v)}>
                {showPrompt ? "中身を閉じる" : `中身を見る・選ぶ（${buildLabel}）`}
              </button>
            </div>
          </>
        ) : (
          <p className="meta">停止の社員なのでプロンプトは出しません。</p>
        )}
        {prompts && showPrompt ? (
          <div className="ab-prompt" id="ab-prompt">
            <div className="ab-prompt-bar" role="group" aria-label="プロンプトの種類">
              <button type="button" className={`ab-btn ${promptKind === "own" ? "is-on" : ""}`} aria-pressed={promptKind === "own"} onClick={() => setPromptKind("own")}>
                自分用
              </button>
              <button
                type="button"
                className={`ab-btn ${promptKind === "share" ? "is-on" : ""}`}
                aria-pressed={promptKind === "share"}
                disabled={!!promptLane}
                title={promptLane ? "レーン別は自分用だけ" : undefined}
                onClick={() => setPromptKind("share")}
              >
                配布用（変数のまま）
              </button>
              {laneKeys.length ? (
                <label className="ab-speed ab-lanepick">
                  <span>レーンを選ぶ</span>
                  <select
                    value={promptLane}
                    onChange={(e) => {
                      setPromptLane(e.target.value);
                      if (e.target.value) setPromptKind("own");
                    }}
                  >
                    <option value="">全部</option>
                    {flow.lanes
                      .filter((l) => laneKeys.includes(l.id))
                      .map((l, k) => (
                        <option key={l.id} value={l.id}>
                          {k + 1}. {l.title}（{byLane.get(l.id)?.length || 0}）
                        </option>
                      ))}
                  </select>
                </label>
              ) : null}
              <CopyButton text={promptText} label="この中身をコピー" className="ab-btn-primary" />
              <span className="meta">
                {promptText.length.toLocaleString()} 字・{promptLane ? byLane.get(promptLane)?.length || 0 : c.nodes} ステップ／AI は呼ばずに差し込みで作成
              </span>
            </div>
            <p className="meta">
              {mode === "diff"
                ? `${flow.agent_id} ${agentName} は既にいるので、作り直さず差分だけ整えるプロンプトです（既存ファイルは上書きしない）。`
                : "新しい社員のプロンプトです。フォルダづくりは「何ができるか」を見せてから。"}
            </p>
            <pre className="ab-prompt-text" tabIndex={0} aria-label="プロンプト全文">
              {promptText}
            </pre>
          </div>
        ) : null}
      </div>
    </section>
  );
}

/** 詳細・AI 向け: いけとも式の工程表（開始トリガー → 番号つきの工程 → 終了報告）と、版・履歴・直し方 */
export function AgentFlowDetail({
  payload,
  flowforgeViewUrl,
  startLabel,
  routes,
}: {
  payload: AgentFlowPayload;
  flowforgeViewUrl?: string;
  /** 開始トリガー（種類・時刻）。registry の trigger・schedule */
  startLabel: string;
  /** 終了報告の行（ツール・チャンネル・何を） */
  routes: { what: string; tool: string; channel: string; note: string }[];
}) {
  const { flow } = payload;
  const c = flow.counts;
  const channels = payload.node_channels || {};
  const [playIndex, setPlayIndex] = useState<number | null>(null);
  const playingId = playIndex === null ? null : flow.nodes[playIndex]?.id;
  const fold = c.nodes > FOLD_OVER;
  const [openLanes, setOpenLanes] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(flow.lanes.map((l, i) => [l.id, !fold || i === 0]))
  );

  // 再生中の工程のレーンは開く
  useEffect(() => {
    if (!playingId) return;
    const lane = flow.nodes.find((n) => n.id === playingId)?.lane;
    if (lane && !openLanes[lane]) setOpenLanes((o) => ({ ...o, [lane]: true }));
  }, [playingId, flow.nodes, openLanes]);

  const byLane = useMemo(() => {
    const m = new Map<string, FlowNode[]>();
    for (const n of flow.nodes) m.set(n.lane, [...(m.get(n.lane) || []), n]);
    return m;
  }, [flow.nodes]);
  const allDocs = c.actor_unconfirmed === c.nodes;

  return (
    <section className="ab-flow-detail" aria-labelledby="ab-table-h">
      <h3 className="ab-h3" id="ab-table-h">工程表（flow.json）</h3>
      <p className="sum">{flow.purpose}</p>
      <dl className="ab-meta">
        <div>
          <dt>版</dt>
          <dd>{flow.version}</dd>
        </div>
        <div>
          <dt>基準日</dt>
          <dd>{flow.reference_date}</dd>
        </div>
        <div>
          <dt>工程</dt>
          <dd>
            {c.nodes}（接続 {c.edges}・やり直し {c.by_kind.retry}・次回へ {c.by_kind.next_run}）
          </dd>
        </div>
        <div>
          <dt>実行時に AI</dt>
          <dd>
            {c.runtime_ai} 工程{c.runtime_ai_unknown ? `（未確認 ${c.runtime_ai_unknown}）` : ""}
          </dd>
        </div>
        <div>
          <dt>実装</dt>
          <dd>
            済 {c.by_impl["実装済"]}・一部 {c.by_impl["一部"]}・手動 {c.by_impl["手動"]}・未 {c.by_impl["未実装"]}
            {c.by_impl["未確認"] ? `・未確認 ${c.by_impl["未確認"]}` : ""}
          </dd>
        </div>
      </dl>
      {flow.source?.kind === "flowforge" ? (
        <p className="ab-note" role="note">
          {allDocs
            ? "FlowForge から移した下書きです。主体は全部「未確認」、入力・出力・成功／失敗は「未記入」のまま（AI で埋めていません）。"
            : `FlowForge から移した下書きに、社員フォルダの文書の根拠がある所だけ書き足しました（工程の「根拠」に行番号。確認は文書まで・実ログは未確認）。未確認の主体 ${c.actor_unconfirmed}。`}
          {flowforgeViewUrl ? (
            <>
              {" "}
              <a href={flowforgeViewUrl} target="_blank" rel="noopener noreferrer">
                元の FlowForge（読むだけの保管） ↗
              </a>
            </>
          ) : null}
        </p>
      ) : flow.source?.kind === "flow.md" ? (
        <p className="ab-note" role="note">
          {`flow.md の図（Mermaid）から機械で移した下書きです。主体は図の記載と文書の根拠がある所だけ（工程の「根拠」に行番号）。未確認の主体 ${c.actor_unconfirmed}。入力・出力・成功／失敗は「未記入」のまま。`}
        </p>
      ) : null}

      <div className="ab-ff-start" role="group" aria-label="開始トリガー">
        <span className="ab-ff-tag ab-ff-tag-start">開始トリガー</span>
        <span>{startLabel || "（registry の trigger・schedule が未記入）"}</span>
      </div>
      {fold ? <p className="meta">{c.nodes} 工程あるので、最初のレーン以外は畳んでいます。</p> : null}
      <div className="ab-lanes">
        {flow.lanes.map((lane, li) => {
          const nodes = byLane.get(lane.id) || [];
          return (
            <details
              key={lane.id}
              className="ab-lane"
              open={openLanes[lane.id]}
              onToggle={(e) => {
                const open = (e.currentTarget as HTMLDetailsElement).open;
                if (open !== openLanes[lane.id]) setOpenLanes((o) => ({ ...o, [lane.id]: open }));
              }}
            >
              <summary>
                <span className="ab-lane-no">{li + 1}</span>
                <span className="ab-lane-title">{lane.title}</span>
                <span className="meta">{nodes.length} 工程</span>
              </summary>
              <ol className="ab-nodes">
                {nodes.map((n) => (
                  <NodeCard
                    key={n.id}
                    node={n}
                    fixPrompt={payload.node_fix_prompts[n.id]}
                    playing={n.id === playingId}
                    channels={channels[n.id]}
                  />
                ))}
              </ol>
            </details>
          );
        })}
      </div>
      <div className="ab-ff-end" role="group" aria-label="終了報告">
        <span className="ab-ff-tag ab-ff-tag-end">終了報告</span>
        {routes.length ? (
          <ul>
            {routes.map((r, k) => (
              <li key={`${r.channel}-${k}`}>
                報告先 ツール: {r.tool}／チャンネル: {r.channel} — {r.what}
                {r.note ? <span className="meta">（{r.note}）</span> : null}
              </li>
            ))}
          </ul>
        ) : (
          <span className="meta">報告先は未記入</span>
        )}
      </div>

      <FlowPlayer flow={flow} index={playIndex} onIndex={setPlayIndex} />

      {flow.decided.length || flow.unconfirmed.length ? (
        <div className="ab-two">
          {flow.decided.length ? (
            <details>
              <summary>決まっている事（{flow.decided.length}）</summary>
              <ul>
                {flow.decided.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            </details>
          ) : null}
          {flow.unconfirmed.length ? (
            <details>
              <summary>まだ確かめていない事（{flow.unconfirmed.length}）</summary>
              <ul>
                {flow.unconfirmed.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </div>
      ) : null}

      <h3 className="ab-h3">見直しの履歴</h3>
      <ul className="ab-history">
        <li>
          <strong>{flow.reference_date}</strong> 版 {flow.version}
          {flow.confirmed_at ? `（本人確認 ${flow.confirmed_at}${flow.confirmed_by ? `・${flow.confirmed_by}` : ""}）` : ""}
        </li>
        {flow.review_log.map((r, k) => (
          <li key={`${r.date}-${k}`}>
            <strong>{r.date}</strong> {r.change}
            {r.by ? <span className="meta">（{r.by}）</span> : null}
            {r.source_url ? (
              <>
                {" "}
                <a href={r.source_url} target="_blank" rel="noopener noreferrer">
                  元のやり取り ↗
                </a>
              </>
            ) : null}
          </li>
        ))}
        {!flow.review_log.length ? (
          <li className="meta">flow.json の review_log はまだ空です（直した時に日付・中身・スレッドのリンクを足す）。</li>
        ) : null}
      </ul>
      <div className="ab-howto">
        <p>
          <strong>この工程を直す時は</strong>: 工程の「この工程を直す」で依頼文をコピー → Claude Code に貼って会話で直す →
          flow.json の差分を PR → マージで画面に反映。番号と ID は変えない。人向けの言い換えは flow.json の plain と各工程の plain_title。
        </p>
        <p className="meta">{FLOW_REFLECT_NOTE}</p>
        {Object.keys(payload.links).length ? (
          <p className="ab-links">
            直す時に読む正本:{" "}
            {Object.entries(payload.links).map(([label, url], k) => (
              <span key={label}>
                {k ? " ・ " : ""}
                <a href={url} target="_blank" rel="noopener noreferrer">
                  {label}
                </a>
              </span>
            ))}
          </p>
        ) : null}
        <p className="meta">正本: {flow.flow_json_path}</p>
      </div>
    </section>
  );
}

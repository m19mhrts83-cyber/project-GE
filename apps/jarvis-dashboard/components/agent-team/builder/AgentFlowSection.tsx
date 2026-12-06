"use client";

import { useEffect, useMemo, useState } from "react";
import { roomOfMember } from "@/lib/agentRoomLedger";
import {
  ACTOR_CLASS,
  ACTOR_KIND,
  FLOW_REFLECT_NOTE,
  type AgentFlowPayload,
  type FlowNode,
} from "@/lib/agentFlow";
import CopyButton from "./CopyButton";
import ReviewLoop, { PromptSummaryBox } from "./ReviewLoop";
import FlowMap from "./FlowMap";
import Icon, { ACTOR_ICON_NAME } from "./Icons";
import { aiPageData, aiPageMarkdown } from "@/lib/agentFlowMap";
import { useBuilderWords } from "./words";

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
          {c === "slack" ? "Slack" : `#${c}`}
        </span>
      ))}
    </span>
  );
}

function NodeCard({
  node,
  fixPrompt,
  channels,
}: {
  node: FlowNode;
  fixPrompt?: string;
  channels?: string[];
}) {
  return (
    <li className={`ab-node ab-a-${ACTOR_CLASS[node.actor] || "unk"}`} id={`step-${node.id}`}>
      <details>
        <summary>
          <span className="ab-node-no">{node.number}</span>
          <span className="ab-chip" title={node.actor} aria-label={`主体 ${node.actor}`}>
            <Icon name={ACTOR_ICON_NAME[node.actor] || "unk"} size={15} />
          </span>
          <span className="ab-node-title">
            <span className="ab-node-kind">{ACTOR_KIND[node.actor] || node.actor}：</span>
            {node.title}
            <ChannelChips channels={channels} />
          </span>
          <code className="ab-node-id">{node.id}</code>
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

/**
 * 人向けの層「仕事の流れ」: 縦の工程図 → 図を見たあとにできる事（1工程を直す・全体を点検・プロンプトを出す）。
 * 松野さんは図を見てから依頼するので、依頼の入口は図のすぐ下に置く。
 */
export function AgentFlowHuman({
  payload,
  agentName,
  startLines,
  ownerLabel,
}: {
  payload: AgentFlowPayload;
  agentName: string;
  /** きっかけ（人向けの言葉）。図のいちばん上に出す */
  startLines: string[];
  /** 人の判断の主語（既定は FlowMap の既定。デモは「オーナー」） */
  ownerLabel?: string;
}) {
  const words = useBuilderWords();
  const { flow, prompts, mode } = payload;
  const c = flow.counts;
  const [promptKind, setPromptKind] = useState<"own" | "share">("own");
  const [showPrompt, setShowPrompt] = useState(false);
  const [promptLane, setPromptLane] = useState("");
  // いけともさんの原文の型で組んだ自分用（サーバーで組み立て。読めない時は null のまま＝自作の文）
  const [iketomo, setIketomo] = useState<{ text: string; source_line: string } | null>(null);
  const [iketomoState, setIketomoState] = useState<"loading" | "ok" | "fallback">(prompts?.iketomo ? "loading" : "fallback");
  useEffect(() => {
    if (!prompts?.iketomo) return;
    let alive = true;
    fetch(`/api/agent-team/prompt?id=${encodeURIComponent(flow.agent_id)}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => {
        if (!alive) return;
        if (j?.ok && typeof j.text === "string") {
          setIketomo({ text: j.text, source_line: j.source_line || "" });
          setIketomoState("ok");
        } else setIketomoState("fallback");
      })
      .catch(() => alive && setIketomoState("fallback"));
    return () => {
      alive = false;
    };
  }, [flow.agent_id, prompts?.iketomo]);

  const byLane = useMemo(() => {
    const m = new Map<string, FlowNode[]>();
    for (const n of flow.nodes) m.set(n.lane, [...(m.get(n.lane) || []), n]);
    return m;
  }, [flow.nodes]);

  const unconfirmedCount = flow.unconfirmed.length + c.actor_unconfirmed;
  const laneKeys = prompts?.lanes ? Object.keys(prompts.lanes) : [];
  const lanePrompt = promptLane && prompts?.lanes ? prompts.lanes[promptLane] : "";
  const ownText = iketomo?.text || prompts?.own || "";
  const promptText = prompts ? lanePrompt || (promptKind === "own" ? ownText : prompts.share) : "";
  const ownSummary = iketomo && prompts?.summaries?.own_iketomo ? prompts.summaries.own_iketomo : prompts?.summaries?.own;

  return (
    <section className="card ab-flow ap-flow" aria-labelledby="ab-flow-h">
      <header className="ap-sec-head">
        <h2 id="ab-flow-h">仕事の流れ</h2>
        <span className="ap-sec-sub">{c.nodes} 工程</span>
        <span className={`ab-state ab-state-${flow.state}`}>{flow.state === "confirmed" ? "本人確認済み" : "下書き"}</span>
      </header>
      <FlowMap flow={flow} nodeChannels={payload.node_channels} fixPrompts={payload.node_fix_prompts} startLines={startLines} mermaid={payload.mermaid} ownerLabel={ownerLabel} />

      <div className="ap-acts" id="ab-acts">
        <h3 className="ap-acts-h">図を見たあとにできる事</h3>
        <p className="ap-acts-lead">
          直したい所は、<strong>{words.fixWho}</strong>に頼めば図と実装に入ります（{words.fixWhere}）。工程を押して作った依頼文を貼っても、話し言葉でも大丈夫です。
        </p>
        <ol className="ap-acts-grid">
          <li className="ap-act">
            <span className="ap-act-no">1</span>
            <div>
              <strong>1つの工程を直す</strong>
              <p>上の図で直したい工程を押すと、{words.fixWho}あての依頼文をコピーするボタンが出ます。</p>
            </div>
          </li>
          <li className="ap-act ap-act-wide">
            <span className="ap-act-no">2</span>
            <div>
              <strong>別の目で点検したい時（任意）</strong>
              <p>点検は必須ではありません。{words.reviewer}など別の AI に、抜けや矛盾を最大7件、工程番号つきで返してもらい、その指摘から{words.fixWho}あての依頼文を作ります。</p>
              {prompts && prompts.summaries && prompts.fix_request ? (
                <ReviewLoop review={prompts.review} ownerBlock={prompts.review_owner_block || ""} fixRequest={prompts.fix_request} summaries={prompts.summaries} />
              ) : prompts ? (
                <CopyButton text={prompts.review} label="点検を頼む文をコピー" />
              ) : (
                <p className="meta">停止の社員なので出しません。</p>
              )}
            </div>
          </li>
          <li className="ap-act ap-act-wide">
            <span className="ap-act-no">3</span>
            <div>
              <strong>{mode === "new" ? "この社員を作る" : "この社員を具体化する"}</strong>
              <p>
                {mode === "new"
                  ? "図の通りで良ければ、作るためのプロンプトを Claude Code に貼ります。"
                  : "既にいる社員なので、作り直さず足りない所だけ整えるプロンプトです。"}
              </p>
              {iketomo ? (
                <p className="ap-source-line">{iketomo.source_line}</p>
              ) : iketomoState === "loading" ? (
                <p className="meta">いけともさんのプロンプトの型を読んでいます…</p>
              ) : null}
              {ownSummary ? <PromptSummaryBox summary={ownSummary} /> : null}
              {prompts ? (
                <div className="ap-act-row">
                  <CopyButton text={ownText} label="プロンプトをコピー" className="ab-btn-primary" />
                  <button type="button" className="ab-btn" aria-expanded={showPrompt} aria-controls="ab-prompt" onClick={() => setShowPrompt((v) => !v)}>
                    {showPrompt ? "全文を閉じる" : "全文を見る"}
                  </button>
                </div>
              ) : (
                <p className="meta">停止の社員なので出しません。</p>
              )}
            </div>
          </li>
        </ol>
        {unconfirmedCount ? (
          <p className="ab-warn">まだ確かめていない所が {unconfirmedCount} 件あります（プロンプトにも一覧が入ります）。</p>
        ) : null}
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
                title={promptLane ? "まとまり別は自分用だけ" : undefined}
                onClick={() => setPromptKind("share")}
              >
                配布用（変数のまま）
              </button>
              {laneKeys.length ? (
                <label className="ab-speed ab-lanepick">
                  <span>まとまりを選ぶ</span>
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
                {promptText.length.toLocaleString()} 字・{promptLane ? byLane.get(promptLane)?.length || 0 : c.nodes} 工程／AI は呼ばずに差し込みで作成
              </span>
            </div>
            <p className="meta">
              {promptLane
                ? "まとまり別は、この家の自作の文です。"
                : promptKind === "share"
                  ? "配布用は、この家の自作の文です（いけともさんの原文は配りません）。"
                  : iketomo
                    ? `${iketomo.source_line}。原文の後ろに「この家の追加」を足しています。`
                    : "いけともさんのプロンプトの型が読めなかったので、この家の自作の文を出しています。"}
            </p>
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
  agent,
}: {
  payload: AgentFlowPayload;
  flowforgeViewUrl?: string;
  /** 開始トリガー（種類・時刻）。registry の trigger・schedule */
  startLabel: string;
  /** 終了報告の行（ツール・チャンネル・何を） */
  routes: { what: string; tool: string; channel: string; note: string }[];
  /** 「データでコピー」に入れる社員の基本（registry のまま） */
  agent: { id: string; name: string; status: string; path: string; trigger?: string; schedule?: string };
}) {
  const words = useBuilderWords();
  const { flow } = payload;
  const c = flow.counts;
  const channels = payload.node_channels || {};
  const fold = c.nodes > FOLD_OVER;
  const [openLanes, setOpenLanes] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(flow.lanes.map((l, i) => [l.id, !fold || i === 0]))
  );

  const byLane = useMemo(() => {
    const m = new Map<string, FlowNode[]>();
    for (const n of flow.nodes) m.set(n.lane, [...(m.get(n.lane) || []), n]);
    return m;
  }, [flow.nodes]);
  const allDocs = c.actor_unconfirmed === c.nodes;
  const dataJson = useMemo(() => JSON.stringify(aiPageData(agent, payload, routes), null, 2), [agent, payload, routes]);
  const dataMd = useMemo(() => aiPageMarkdown(agent, payload, routes), [agent, payload, routes]);

  return (
    <section className="ab-flow-detail" aria-labelledby="ab-table-h">
      <div className="ap-data" id="ai-data">
        <div className="ap-data-text">
          <strong>
            <Icon name="data" size={16} /> AI に渡すデータ
          </strong>
          <span className="meta">
            工程 {c.nodes}・線 {c.edges}・報告先 {routes.length}。欄の名前は flow.json のまま、未記入は「未記入」のまま渡します。
          </span>
        </div>
        <div className="ap-data-btns">
          <CopyButton text={dataJson} label="JSON でコピー" />
          <CopyButton text={dataMd} label="表（Markdown）でコピー" />
        </div>
      </div>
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

      <span id="ai-unconfirmed" className="ap-anchor" />
      {c.actor_unconfirmed ? (
        <p className="meta">だれがやるかを確かめていない工程: {c.actor_unconfirmed}（工程表で主体が「未確認」の行）</p>
      ) : null}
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
            <details open>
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

      <h3 className="ab-h3" id="ai-history">見直しの履歴</h3>
      <ul className="ab-history">
        <li>
          <strong>{flow.reference_date}</strong> 版 {flow.version}
          {flow.confirmed_at ? `（本人確認 ${flow.confirmed_at}${flow.confirmed_by ? `・${flow.confirmed_by}` : ""}）` : ""}
        </li>
        {flow.review_log.map((r, k) => (
          <li key={`${r.date}-${k}`}>
            <strong>{r.date}</strong> {r.change}
            {r.decided_by ? <span>・決定: {r.decided_by}</span> : <span className="ab-miss">・決定: 未記入</span>}
            {r.why ? <span>・なぜ: {r.why}</span> : <span className="ab-miss">・なぜ: 未記入</span>}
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
          <li className="meta">flow.json の review_log はまだ空です（直した時に日付・何を・誰の決定で・なぜを足す）。</li>
        ) : null}
      </ul>
      {words.ledger && roomOfMember(flow.agent_id) ? (
        <p className="meta" style={{ margin: "4px 0 0" }}>
          <a href={`/agent-team#room-ledger-${roomOfMember(flow.agent_id)}`} style={{ textDecoration: "underline" }}>
            {roomOfMember(flow.agent_id)} 室の台帳で見る
          </a>
          （室の全員の設計の変更を、{words.rebuild}まとめた物）
        </p>
      ) : null}
      <div className="ab-howto">
        <p>
          <strong>この工程を直す時は</strong>: 工程の「この工程を直す」で依頼文をコピー → {words.fixWho}に貼って会話で直す →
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

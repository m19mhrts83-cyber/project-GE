"use client";

import { useMemo, useState } from "react";
import { ACTOR_CLASS, CHANNEL_WORD, type AgentFlow } from "@/lib/agentFlow";
import { buildFlowMap, isKeyStep, summarize, type MapJump, type MapStep } from "@/lib/agentFlowMap";
import CopyButton from "./CopyButton";
import FlowDiagram from "./FlowDiagram";
import Icon, { ACTOR_ICON_NAME } from "./Icons";
import { useBuilderWords } from "./words";

/** これより多い工程は、最初のまとまり以外を畳んで出す（スマホで長くなりすぎないように） */
const FOLD_OVER = 16;
/** これより多い工程は、最初に「要点だけ」（始まり・松野さんが決める所・知らせる所・終わり）を出す */
const SUMMARY_OVER = 12;

/** 主体の人向けの言い方（上の層は平易な言葉。下の層は flow.json の言葉のまま） */
const ACTOR_WORD: Record<string, string> = {
  人: "人",
  AI: "AI がやる",
  プログラム: "決まった手順（AI なし）",
  外部サービス: "外のサービス",
  未確認: "だれがやるか確かめていない",
};

const IMPL_WORD: Record<string, string> = {
  実装済: "できている",
  一部: "一部だけ",
  手動: "手でやっている",
  未実装: "まだ",
  未確認: "確かめていない",
};
const IMPL_CLASS: Record<string, string> = { 実装済: "done", 一部: "part", 手動: "manual", 未実装: "todo", 未確認: "unk" };

function Channel({ id }: { id: string }) {
  const word = CHANNEL_WORD[id];
  return (
    <span className={`ab-ch ab-ch-${id}`}>
      {id === "slack" ? "Slack" : `#${id}`}
      {word ? <span className="fm-ch-word">{word}</span> : null}
    </span>
  );
}

/**
 * 縦の工程図（社員ページの人向けの層）。記法は4つだけ:
 *  1. ふつうの流れ ＝ 縦の実線と「→ 番号」の札
 *  2. 合図・報告 ＝ 上の「きっかけ」と、工程の右下に出るチャンネルの札（報告＝緑・相談＝橙・異常＝赤）
 *  3. 人の判断点 ＝ ひし形の番号と橙の枠
 *  4. 失敗時の戻り ＝ 破線の「↩ 番号 に戻る」（次回の基準へは「⤴」）
 * 工程を押すと、その工程を直す依頼文をコピーできる（図を見てから依頼するため）。
 * 工程の多い図（13 以上）は、最初に要点だけを出し、間の工程は「ほか n 工程」に畳む。
 * どの工程からも「詳細」で、下の層（入力・出力・成功と失敗）の同じ番号へ飛べる。つながり図の箱を押しても同じ。
 */
export default function FlowMap({
  flow,
  nodeChannels,
  fixPrompts,
  startLines,
  mermaid,
  ownerLabel = "本人",
}: {
  flow: AgentFlow;
  nodeChannels?: Record<string, string[]>;
  fixPrompts: Record<string, string>;
  /** きっかけ（いつ・何で動き出すか）。人向けの言葉 */
  startLines: string[];
  mermaid: { normal: string; all: string; plain?: string };
  /** 人の判断の主語（デモは「オーナー」） */
  ownerLabel?: string;
}) {
  const words = useBuilderWords();
  const lanes = useMemo(() => buildFlowMap(flow, nodeChannels || {}), [flow, nodeChannels]);
  const total = flow.nodes.length;
  const fold = total > FOLD_OVER;
  const [view, setView] = useState<"steps" | "graph">("steps");
  const [showReturns, setShowReturns] = useState(true);
  const [selected, setSelected] = useState("");
  const allSteps = useMemo(() => lanes.flatMap((l) => l.steps), [lanes]);
  const keyCount = useMemo(() => allSteps.filter(isKeyStep).length, [allSteps]);
  // 要点だけにして減る時だけ、要点だけを選べるようにする
  const canSummarize = total > SUMMARY_OVER && keyCount < total;
  const [mode, setMode] = useState<"summary" | "all">(canSummarize ? "summary" : "all");
  const [openGaps, setOpenGaps] = useState<Record<string, boolean>>({});
  const rows = useMemo(() => summarize(lanes), [lanes]);
  /** つながり図で押した工程 */
  const [picked, setPicked] = useState("");
  const pickedStep = allSteps.find((s) => s.node.id === picked);
  const count = (f: (s: MapStep) => boolean) => allSteps.filter(f).length;
  const [open, setOpen] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(lanes.map((l, i) => [l.id, !fold || i === 0]))
  );
  const allOpen = lanes.every((l) => open[l.id]);
  const returnsCount = lanes.reduce((n, l) => n + l.steps.reduce((m, s) => m + s.returns.length, 0), 0);
  const laneOf = useMemo(() => new Map(lanes.flatMap((l) => l.steps.map((s) => [s.node.id, l.id] as const))), [lanes]);

  function goTo(id: string) {
    const lane = laneOf.get(id);
    if (lane) setOpen((o) => ({ ...o, [lane]: true }));
    // 要点だけの時に、畳んである工程へ飛ぶなら全部の工程に切り替える
    const target = allSteps.find((s) => s.node.id === id);
    if (mode === "summary" && target && !isKeyStep(target)) setMode("all");
    setView("steps");
    setSelected(id);
    // 畳んでいたまとまりが開いてから動かす
    requestAnimationFrame(() => {
      const el = document.getElementById(`fm-${id}`);
      const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      el?.scrollIntoView({ block: "center", behavior: calm ? "auto" : "smooth" });
    });
  }

  // Jump・Step は部品にせず関数として呼ぶ（押すたびに作り直されてフォーカスが外れないように）
  function Jump({ j }: { j: MapJump }) {
    const back = j.kind === "retry" || j.kind === "next_run";
    const limit = [j.maxRetry != null ? `最大${j.maxRetry}回` : "", j.stopCondition ? `止める条件: ${j.stopCondition}` : ""]
      .filter(Boolean)
      .join("・");
    return (
      <button key={`${j.kind}-${j.toId}-${j.condition}`} type="button" className={`fm-jump fm-jump-${j.kind}`} onClick={() => goTo(j.toId)} title={j.toTitle}>
        <Icon name={j.kind === "retry" ? "retry" : j.kind === "next_run" ? "nextrun" : "next"} size={14} />
        <span className="fm-jump-to">
          {j.kind === "retry" ? `${j.toNumber} に戻る` : j.kind === "next_run" ? `次回から ${j.toNumber} の基準へ` : `${j.toNumber} へ`}
        </span>
        {j.condition ? <span className="fm-jump-if">{j.condition}</span> : null}
        {back && limit ? <span className="fm-jump-limit">{limit}</span> : null}
      </button>
    );
  }

  function Step({ s, brief = false, linked = false }: { s: MapStep; brief?: boolean; linked?: boolean }) {
    const n = s.node;
    const on = selected === n.id;
    const impl = IMPL_CLASS[n.implementation] || "unk";
    return (
      <li
        key={n.id}
        id={`fm-${n.id}`}
        className={`fm-step ab-a-${ACTOR_CLASS[n.actor] || "unk"}${s.isDecision ? " is-decision" : ""}${on ? " is-on" : ""}${
          s.linkedFromPrev || linked ? " is-linked" : ""
        }`}
      >
        <div className="fm-rail" aria-hidden="true">
          <span className="fm-no">
            <span>{n.number}</span>
          </span>
        </div>
        <div className="fm-card">
          <button type="button" className="fm-main" aria-expanded={on} onClick={() => setSelected(on ? "" : n.id)}>
            <span className="fm-kind">
              <Icon name={ACTOR_ICON_NAME[n.actor] || "unk"} size={15} />
              {s.isDecision ? `${ownerLabel}が決める` : ACTOR_WORD[n.actor] || n.actor}
              {s.isStart ? <span className="fm-edge-tag">ここから</span> : null}
              {s.isEnd ? <span className="fm-edge-tag">ここで終わり</span> : null}
            </span>
            <span className="fm-title">
              <span className="ab-sr">工程 {n.number}：</span>
              {s.title}
            </span>
            <span className={`fm-impl fm-impl-${impl}`}>{IMPL_WORD[n.implementation] || n.implementation}</span>
          </button>
          {s.channels.length ? (
            <p className="fm-out">
              <Icon name="megaphone" size={14} />
              <span className="ab-sr">知らせる先：</span>
              {s.channels.map((c) => (
                <Channel key={c} id={c} />
              ))}
            </p>
          ) : null}
          {!brief && (s.nexts.length || (showReturns && s.returns.length)) ? (
            <p className="fm-jumps">
              {s.nexts.map((j) => (
                Jump({ j })
              ))}
              {showReturns ? s.returns.map((j) => Jump({ j })) : null}
            </p>
          ) : null}
          <a className="fm-detail" href={`#step-${n.id}`} aria-label={`工程 ${n.number} の詳細（入力・出力・成功と失敗）を見る`}>
            詳細
            <Icon name="next" size={12} />
          </a>
          {on ? (
            <div className="fm-act">
              {s.isDecision && n.decision && n.decision !== "未記入" ? <p className="fm-act-note">決める事: {n.decision}</p> : null}
              <div className="fm-act-row">
                {fixPrompts[n.id] ? <CopyButton text={fixPrompts[n.id]} label="この工程を直す依頼文をコピー" className="ab-btn-primary" /> : null}
                <a className="ab-btn" href={`#step-${n.id}`}>
                  入力・出力などの詳細を見る
                </a>
                {brief ? (
                  <button type="button" className="ab-btn" onClick={() => { setMode("all"); goTo(n.id); }}>
                    前後の工程も出す
                  </button>
                ) : null}
              </div>
              <p className="fm-act-hint">コピーした文を{words.fixWho}に貼ると、この工程だけを話して直せます。</p>
            </div>
          ) : null}
        </div>
      </li>
    );
  }

  return (
    <div className="fm">
      <div className="fm-bar" role="group" aria-label="図の表示">
        <span className="fm-seg">
          <button type="button" className={`ab-btn ${view === "steps" ? "is-on" : ""}`} aria-pressed={view === "steps"} onClick={() => setView("steps")}>
            工程図
          </button>
          <button type="button" className={`ab-btn ${view === "graph" ? "is-on" : ""}`} aria-pressed={view === "graph"} onClick={() => setView("graph")}>
            つながり図
          </button>
        </span>
        {view === "steps" ? (
          <>
            {canSummarize ? (
              <span className="fm-seg" role="group" aria-label="出す工程">
                <button type="button" className={`ab-btn ${mode === "summary" ? "is-on" : ""}`} aria-pressed={mode === "summary"} onClick={() => setMode("summary")}>
                  要点だけ（{keyCount}）
                </button>
                <button type="button" className={`ab-btn ${mode === "all" ? "is-on" : ""}`} aria-pressed={mode === "all"} onClick={() => setMode("all")}>
                  全部（{total}）
                </button>
              </span>
            ) : null}
            {mode === "all" && returnsCount ? (
              <label className="fm-check">
                <input type="checkbox" checked={showReturns} onChange={(e) => setShowReturns(e.target.checked)} />
                戻りも出す（{returnsCount}）
              </label>
            ) : null}
            {mode === "all" && lanes.length > 1 ? (
              <button
                type="button"
                className="ab-btn ab-btn-ghost fm-all"
                onClick={() => setOpen(Object.fromEntries(lanes.map((l) => [l.id, !allOpen])))}
              >
                {allOpen ? "まとまりを畳む" : "全部開く"}
              </button>
            ) : null}
          </>
        ) : null}
      </div>

      {view === "graph" ? (
        <>
          <FlowDiagram normal={mermaid.normal} all={mermaid.all} plain={mermaid.plain} onPick={setPicked} picked={picked} />
          {pickedStep ? (
            <div className="fm-picked" role="status">
              <p className="fm-picked-title">
                <span className="fm-picked-no">{pickedStep.node.number}</span>
                {pickedStep.title}
              </p>
              <div className="fm-act-row">
                <a className="ab-btn ab-btn-primary" href={`#step-${pickedStep.node.id}`}>
                  入力・出力などの詳細を見る
                </a>
                <button type="button" className="ab-btn" onClick={() => goTo(pickedStep.node.id)}>
                  工程図でこの工程を見る
                </button>
                {fixPrompts[pickedStep.node.id] ? <CopyButton text={fixPrompts[pickedStep.node.id]} label="この工程を直す依頼文をコピー" /> : null}
              </div>
            </div>
          ) : (
            <p className="fm-foot">図の箱を押すと、その工程の詳細へ飛べます。</p>
          )}
        </>
      ) : (
        <>
          <ul className="fm-legend" aria-label="図の見方">
            <li>
              <span className="fm-lg fm-lg-flow" aria-hidden="true" />
              ふつうの流れ
            </li>
            <li>
              <span className="fm-lg-ico fm-lg-out">
                <Icon name="megaphone" size={13} />
              </span>
              合図・報告
            </li>
            <li>
              <span className="fm-lg-ico fm-lg-decide">
                <Icon name="decide" size={13} />
              </span>
              {ownerLabel}が決める所
            </li>
            <li>
              <span className="fm-lg fm-lg-back" aria-hidden="true" />
              失敗した時の戻り
            </li>
            <li className="fm-lg-impl">
              <span className="fm-lg-impl-h">工程の右の札（実装の状態）:</span>
              {Object.keys(IMPL_WORD).map((k) => (
                <span key={k} className={`fm-impl fm-impl-${IMPL_CLASS[k]}`}>
                  {IMPL_WORD[k]}
                </span>
              ))}
            </li>
          </ul>
          <div className="fm-start">
            <span className="fm-cap fm-cap-start">
              <Icon name="play" size={13} />
              きっかけ
            </span>
            {startLines.length ? (
              <ul>
                {startLines.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            ) : (
              <span className="meta">まだ書いていません</span>
            )}
          </div>
          {canSummarize ? (
            <p className="fm-sum" aria-live="polite">
              全 {total} 工程のうち、
              {mode === "summary" ? <b>要点の {keyCount} 工程</b> : <b>全部</b>}
              を出しています。{ownerLabel}が決める所 <b>{count((s) => s.isDecision)}</b>・知らせる所 <b>{count((s) => s.channels.length > 0)}</b>・始まり{" "}
              <b>{count((s) => s.isStart)}</b>・終わり <b>{count((s) => s.isEnd)}</b>
            </p>
          ) : null}
          {mode === "summary" ? (
            <ol className="fm-steps fm-steps-sum">
              {rows.map((r) =>
                r.kind === "step" ? (
                  Step({ s: r.step, brief: true, linked: true })
                ) : openGaps[r.id] ? (
                  r.steps.map((s) => Step({ s, brief: true, linked: true }))
                ) : (
                  <li key={`gap-${r.id}`} className="fm-gap is-linked">
                    <div className="fm-rail" aria-hidden="true">
                      <span className="fm-gap-dot" />
                    </div>
                    <button type="button" className="fm-gap-btn" aria-expanded={false} onClick={() => setOpenGaps((o) => ({ ...o, [r.id]: true }))}>
                      <span className="fm-gap-n">
                        ほか {r.steps.length} 工程（{r.steps[0].node.number}
                        {r.steps.length > 1 ? `〜${r.steps[r.steps.length - 1].node.number}` : ""}）
                      </span>
                      <span className="fm-gap-names">{r.steps.map((s) => s.title).join(" → ")}</span>
                    </button>
                  </li>
                )
              )}
            </ol>
          ) : null}
          {mode === "all" && lanes.map((lane, li) =>
            lanes.length === 1 ? (
              <ol key={lane.id} className="fm-steps">
                {lane.steps.map((s) => Step({ s }))}
              </ol>
            ) : (
              <details
                key={lane.id}
                className="fm-lane"
                open={open[lane.id]}
                onToggle={(e) => {
                  const o = (e.currentTarget as HTMLDetailsElement).open;
                  if (o !== !!open[lane.id]) setOpen((p) => ({ ...p, [lane.id]: o }));
                }}
              >
                <summary>
                  <span className="fm-lane-no">{li + 1}</span>
                  <span className="fm-lane-title">{lane.title}</span>
                  <span className="fm-lane-meta">
                    {lane.steps[0].node.number}〜{lane.steps[lane.steps.length - 1].node.number}
                    {lane.decisions ? (
                      <span className="fm-lane-decide">
                        <Icon name="decide" size={12} />
                        判断 {lane.decisions}
                      </span>
                    ) : null}
                    {lane.channels.map((c) => (
                      <Channel key={c} id={c} />
                    ))}
                  </span>
                </summary>
                <ol className="fm-steps">
                  {lane.steps.map((s) => Step({ s }))}
                </ol>
              </details>
            )
          )}
          <p className="fm-foot">工程を押すと、その工程を直す依頼文をコピーできます。「詳細」で、入力・出力・成功と失敗の欄へ飛べます。</p>
        </>
      )}
    </div>
  );
}

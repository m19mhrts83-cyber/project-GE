"use client";

import { useEffect, useRef, useState } from "react";
import { ACTOR_CLASS, ACTOR_ICON, nextSteps, type AgentFlow } from "@/lib/agentFlow";
import { useReducedMotion } from "./useReducedMotion";

const SPEEDS = [0.5, 1, 2] as const;
const BASE_MS = 2600;

function short(text: string, n = 90): string {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > n ? `${t.slice(0, n - 1)}…` : t;
}

/**
 * ▶ 工程を再生: flow.json の工程を番号順に1つずつ光らせ、「誰が・何を・次はどこへ」を一言で出す。
 * 視差効果を減らす設定の時は自動で進めない（前後送りだけ・動きなし）。
 */
export default function FlowPlayer({
  flow,
  index,
  onIndex,
}: {
  flow: AgentFlow;
  index: number | null;
  onIndex: (i: number | null) => void;
}) {
  const reduced = useReducedMotion();
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const railRef = useRef<HTMLOListElement>(null);
  const nodes = flow.nodes;
  const i = index ?? 0;
  const cur = nodes[i];
  const total = nodes.length;

  useEffect(() => {
    if (!playing || reduced || index === null) return;
    if (i >= total - 1) {
      setPlaying(false);
      return;
    }
    const t = window.setTimeout(() => onIndex(i + 1), BASE_MS / speed);
    return () => window.clearTimeout(t);
  }, [playing, reduced, index, i, total, speed, onIndex]);

  useEffect(() => {
    if (index === null) return;
    // 今の番号が常に見えるよう、丸の並びだけを横に送る（ページ全体は動かさない）
    const rail = railRef.current;
    const el = rail?.querySelector<HTMLElement>(`[data-i="${index}"]`);
    if (rail && el) {
      const left = el.offsetLeft - (rail.clientWidth - el.clientWidth) / 2;
      rail.scrollTo({ left: Math.max(0, left), behavior: reduced ? "auto" : "smooth" });
    }
  }, [index, reduced]);

  if (!cur) return null;
  const next = nextSteps(flow, cur.id);
  const lane = flow.lanes.find((l) => l.id === cur.lane);
  const started = index !== null;

  return (
    <section className="ab-player" aria-label="工程の再生">
      <div className="ab-player-bar">
        {!started ? (
          <button
            type="button"
            className="ab-btn ab-btn-primary"
            onClick={() => {
              onIndex(0);
              setPlaying(!reduced);
            }}
          >
            ▶ 工程を再生
          </button>
        ) : (
          <>
            <button type="button" className="ab-btn" onClick={() => onIndex(Math.max(0, i - 1))} disabled={i === 0} aria-label="前の工程">
              ◀
            </button>
            {!reduced ? (
              <button
                type="button"
                className="ab-btn ab-btn-primary"
                onClick={() => {
                  if (i >= total - 1) onIndex(0);
                  setPlaying((p) => !p);
                }}
                aria-label={playing ? "一時停止" : "再生"}
              >
                {playing ? "❚❚ 一時停止" : "▶ 再生"}
              </button>
            ) : null}
            <button type="button" className="ab-btn" onClick={() => onIndex(Math.min(total - 1, i + 1))} disabled={i >= total - 1} aria-label="次の工程">
              ▶
            </button>
            {!reduced ? (
              <label className="ab-speed">
                速さ{" "}
                <select value={speed} onChange={(e) => setSpeed(Number(e.target.value) as (typeof SPEEDS)[number])}>
                  {SPEEDS.map((s) => (
                    <option key={s} value={s}>
                      {s}×
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <button
              type="button"
              className="ab-btn ab-btn-ghost"
              onClick={() => {
                setPlaying(false);
                onIndex(null);
              }}
            >
              閉じる
            </button>
          </>
        )}
        <span className="meta ab-player-count" aria-live="polite">
          {started ? `${i + 1} / ${total}` : `${total} 工程`}
          {reduced && started ? "（動きを減らす設定のため手で送ります）" : ""}
        </span>
      </div>

      {started ? (
        <>
          <ol className="ab-rail" ref={railRef} aria-label="工程の並び">
            {nodes.map((n, k) => (
              <li key={n.id} data-i={k}>
                <button
                  type="button"
                  className={`ab-rail-dot ab-a-${ACTOR_CLASS[n.actor] || "unk"} ${k === i ? "is-on" : ""} ${k < i ? "is-done" : ""}`}
                  onClick={() => {
                    setPlaying(false);
                    onIndex(k);
                  }}
                  aria-label={`工程 ${n.number} ${n.title}`}
                  aria-current={k === i ? "step" : undefined}
                >
                  {n.number}
                </button>
              </li>
            ))}
          </ol>
          <div className="ab-rail-progress" aria-hidden>
            <span style={{ width: `${((i + 1) / total) * 100}%` }} />
          </div>
          <div className={`ab-stage ab-a-${ACTOR_CLASS[cur.actor] || "unk"}`} key={cur.id} aria-live="polite">
            <p className="ab-stage-lane">{lane?.title || cur.lane}</p>
            <p className="ab-stage-who">
              <span className="ab-chip" aria-hidden>
                {ACTOR_ICON[cur.actor] || "❔"}
              </span>
              <strong>誰が</strong> {cur.actor}
              {cur.executor && cur.executor !== "未記入" ? <span className="meta">（{short(cur.executor, 40)}）</span> : null}
            </p>
            <h3 className="ab-stage-title">
              工程 {cur.number}　{cur.title}
            </h3>
            <p>
              <strong>何を</strong> {short(cur.process)}
            </p>
            <p>
              <strong>次はどこへ</strong>{" "}
              {next.length
                ? next.map((x, k) => (
                    <span key={x.node.id}>
                      {k ? " ／ " : ""}
                      {x.node.number} {short(x.node.title, 24)}
                      {x.edge.condition ? <span className="meta">（{short(x.edge.condition, 20)}）</span> : null}
                    </span>
                  ))
                : "（ここで終わり／矢印なし）"}
            </p>
          </div>
        </>
      ) : null}
    </section>
  );
}

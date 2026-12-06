"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { ACTOR_CLASS, type AgentFlow } from "@/lib/agentFlow";
import { buildStory, storySeconds, type StoryScene } from "@/lib/agentFlowStory";
import Icon, { ACTOR_ICON_NAME, type IconName } from "./Icons";
import { useReducedMotion } from "./useReducedMotion";

const SPEEDS = [0.5, 1, 2] as const;
/** 工程の丸1つぶんの横幅（px）。カメラ（横の送り）と戻りの弧は、この幅から位置を計算する */
const SLOT = 68;
const RAIL_H = 124;
const RAIL_Y = 84;

const IMPL_WORD: Record<string, string> = { 実装済: "できている", 一部: "一部だけ", 手動: "手でやっている", 未実装: "まだ", 未確認: "確かめていない" };
const ACTOR_SHORT: Record<string, string> = { 人: "人", AI: "AI", プログラム: "プログラム", 外部サービス: "外のサービス", 未確認: "未確認" };

/** 再生を外から始める合図（頭の「流れを再生で振り返る」から） */
export const STORY_PLAY_EVENT = "flowstory:play";

type Token = { key: string; kind: "trigger" | "step" | "end"; nodeId?: string; number?: number; actor?: string; title: string; scene: number };

function sceneIcon(s: StoryScene): IconName {
  if (s.kind === "trigger") return "bolt";
  if (s.kind === "end") return "megaphone";
  if (s.kind === "return") return s.returnKind === "next_run" ? "nextrun" : "retry";
  return ACTOR_ICON_NAME[s.actor || ""] || "unk";
}

/**
 * 流れを再生（2026-12-06）: 社員の工程を、動画のように1場面ずつ送る。
 * 場面と字幕は flow.json の写しから buildStory が組み立てる（再生の時に AI は呼ばない）。
 * - 上の細い帯＝場面の進み。まん中＝工程の並び（今の工程が光り、カメラが横に送る）。下＝字幕
 * - 戻りは、条件の字幕つきで点線の弧を流し、戻る先までカメラを送る
 * - 動きを減らす設定の時は、動きを止めて紙芝居のように切り替える
 */
export default function FlowStory({
  flow,
  nodeChannels,
  startLines,
  endLines,
  ownerLabel,
  agentLabel,
  theater = false,
  autoPlay = false,
  initialSpeed = 1,
}: {
  flow: AgentFlow;
  nodeChannels?: Record<string, string[]>;
  startLines: string[];
  endLines: string[];
  ownerLabel: string;
  /** 画面の左上に出す名前（例: 311 送信前品質係） */
  agentLabel: string;
  /** 再生だけのページ（動画の書き出し・講座での紹介用）。画面いっぱいに出す */
  theater?: boolean;
  autoPlay?: boolean;
  initialSpeed?: (typeof SPEEDS)[number];
}) {
  const reduced = useReducedMotion();
  const scenes = useMemo(
    () => buildStory({ flow, nodeChannels, startLines, endLines, ownerLabel }),
    [flow, nodeChannels, startLines, endLines, ownerLabel]
  );
  const tokens = useMemo<Token[]>(() => {
    const out: Token[] = [];
    scenes.forEach((s, i) => {
      if (s.kind === "trigger") out.push({ key: s.key, kind: "trigger", title: "きっかけ", scene: i });
      else if (s.kind === "step") out.push({ key: s.key, kind: "step", nodeId: s.nodeId!, number: s.number!, actor: s.actor || "未確認", title: s.title, scene: i });
      else if (s.kind === "end") out.push({ key: s.key, kind: "end", title: "最後に知らせる", scene: i });
    });
    return out;
  }, [scenes]);
  const slotOfNode = useMemo(() => new Map(tokens.map((t, k) => [t.nodeId || t.key, k])), [tokens]);
  const returns = useMemo(
    () =>
      scenes
        .map((s, i) => ({ s, i }))
        .filter((x) => x.s.kind === "return")
        .map((x) => ({ scene: x.i, key: x.s.key, from: slotOfNode.get(x.s.nodeId!) ?? 0, to: slotOfNode.get(x.s.toNodeId!) ?? 0, next: x.s.returnKind === "next_run" })),
    [scenes, slotOfNode]
  );

  const [idx, setIdx] = useState(0);
  const [started, setStarted] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [done, setDone] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(initialSpeed);
  /** 戻りの場面: 0＝戻る元を映す、1＝戻る先までカメラを送る */
  const [retPhase, setRetPhase] = useState(0);
  const elapsed = useRef(0);
  const fillRef = useRef<HTMLElement>(null);
  const rootRef = useRef<HTMLElement>(null);
  const scene = scenes[Math.min(idx, scenes.length - 1)];
  const total = scenes.length;

  const paintFill = (r: number) => {
    if (fillRef.current) fillRef.current.style.transform = `scaleX(${r})`;
  };
  const go = useCallback(
    (i: number, play?: boolean) => {
      const next = Math.max(0, Math.min(total - 1, i));
      elapsed.current = 0;
      setRetPhase(0);
      setIdx(next);
      setStarted(true);
      setDone(false);
      if (play !== undefined) setPlaying(play);
      requestAnimationFrame(() => paintFill(0));
    },
    [total]
  );

  // 再生の時計。場面の長さ（字の量で決まる）÷ 速さ。止めた所から続けられるよう、経過は ref に持つ
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    const tick = (now: number) => {
      elapsed.current += (now - last) * speed;
      last = now;
      const r = Math.min(1, elapsed.current / scene.ms);
      paintFill(r);
      if (scene.kind === "return" && r > 0.42) setRetPhase(1);
      if (r >= 1) {
        if (idx >= total - 1) {
          setPlaying(false);
          setDone(true);
        } else {
          elapsed.current = 0;
          setRetPhase(0);
          setIdx(idx + 1);
        }
        return;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, idx, speed, scene, total]);

  // 頭の「流れを再生で振り返る」から: ここまで送って最初から再生
  useEffect(() => {
    const onPlay = () => {
      rootRef.current?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
      go(0, true);
    };
    window.addEventListener(STORY_PLAY_EVENT, onPlay);
    return () => window.removeEventListener(STORY_PLAY_EVENT, onPlay);
  }, [go, reduced]);

  useEffect(() => {
    if (autoPlay) go(0, true);
  }, [autoPlay, go]);

  const toggle = () => {
    if (!started || done) return go(0, true);
    setPlaying((p) => !p);
  };
  const onKey = (e: KeyboardEvent) => {
    if ((e.target as HTMLElement).closest("select, a")) return;
    if (e.key === "ArrowRight") go(idx + 1, playing);
    else if (e.key === "ArrowLeft") go(idx - 1, playing);
    else if (e.key === " " && (e.target as HTMLElement).tagName !== "BUTTON") {
      e.preventDefault();
      toggle();
    }
  };

  if (!scenes.length) return null;

  // 今光らせる丸と、カメラの位置
  const curSlot = scene.kind === "return" ? slotOfNode.get(scene.nodeId!) ?? 0 : tokens.findIndex((t) => t.scene === idx);
  const toSlot = scene.kind === "return" ? slotOfNode.get(scene.toNodeId!) ?? 0 : -1;
  const camSlot = scene.kind === "return" && retPhase === 1 ? toSlot : curSlot;
  const camX = camSlot * SLOT + SLOT / 2;
  const reachedSlot = started ? curSlot : -1;
  const actorCls = scene.kind === "return" ? "ret" : scene.actor ? ACTOR_CLASS[scene.actor] || "unk" : scene.kind === "end" ? "end" : "start";
  const secs = storySeconds(scenes);
  const stepCount = tokens.filter((t) => t.kind === "step").length;
  const railW = tokens.length * SLOT;

  return (
    <section
      ref={rootRef}
      id="flow-story"
      className={`fs ${theater ? "fs-theater" : "card"}`}
      aria-label="流れを再生"
      data-playing={playing ? "1" : "0"}
      data-story-done={done ? "1" : "0"}
      data-story-scene={idx}
      onKeyDown={onKey}
    >
      {theater ? null : (
        <header className="ap-sec-head fs-head">
          <h2>流れを再生</h2>
          <span className="ap-sec-sub">
            {stepCount} 工程・約 {secs} 秒
          </span>
          <span className="fs-head-note">字幕は工程の記録から決まった型で作ります（再生の時に AI は呼びません）</span>
        </header>
      )}

      <div className={`fs-screen fs-k-${actorCls} ${started ? "is-started" : ""}`} style={{ ["--fs-speed" as string]: speed } as CSSProperties}>
        <div className="fs-top">
          <span className="fs-label">{agentLabel}</span>
          <span className="fs-count" aria-hidden="true">
            {started ? `${idx + 1} / ${total}` : `全 ${total} 場面`}
          </span>
        </div>
        <div className="fs-segs" aria-hidden="true">
          {scenes.map((s, k) => (
            <span key={s.key} className={`fs-seg fs-k-${s.kind === "return" ? "ret" : s.actor ? ACTOR_CLASS[s.actor] || "unk" : s.kind === "end" ? "end" : "start"}`}>
              <i ref={k === idx ? fillRef : undefined} style={started && k < idx ? { transform: "scaleX(1)" } : k === idx ? undefined : { transform: "scaleX(0)" }} />
            </span>
          ))}
        </div>

        <div className={`fs-rail ${returns.length ? "" : "no-arcs"}`}>
          <div className="fs-track" style={{ width: railW, transform: started ? `translateX(${-camX}px)` : undefined }} data-pan={scene.kind === "return" && retPhase === 1 ? "far" : "near"}>
            <svg className="fs-wires" width={railW} height={RAIL_H} viewBox={`0 0 ${railW} ${RAIL_H}`} aria-hidden="true" focusable="false">
              <defs>
                <marker id="fs-arrow" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                  <path d="M0 0 10 5 0 10Z" fill="rgba(196,181,253,0.45)" />
                </marker>
                <marker id="fs-arrow-on" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                  <path d="M0 0 10 5 0 10Z" fill="#c4b5fd" />
                </marker>
              </defs>
              <line className="fs-wire" x1={SLOT / 2} y1={RAIL_Y} x2={railW - SLOT / 2} y2={RAIL_Y} />
              {returns.map((r) => {
                const x1 = r.from * SLOT + SLOT / 2;
                const x2 = r.to * SLOT + SLOT / 2;
                const h = Math.min(62, 26 + Math.abs(r.from - r.to) * 7);
                const y = RAIL_Y - 24;
                return (
                  <path
                    key={r.key}
                    className={`fs-arc ${r.scene === idx && started ? "is-on" : ""} ${r.next ? "is-next" : ""}`}
                    d={`M ${x1} ${y} C ${x1} ${y - h}, ${x2} ${y - h}, ${x2} ${y}`}
                    markerEnd={r.scene === idx && started ? "url(#fs-arrow-on)" : "url(#fs-arrow)"}
                  />
                );
              })}
            </svg>
            <span className="fs-wire-on" style={{ width: Math.max(0, reachedSlot) * SLOT, left: SLOT / 2 }} aria-hidden="true" />
            <ol className="fs-tokens" aria-label="工程の並び（押すとそこから再生）">
              {tokens.map((t, k) => {
                const on = started && k === curSlot;
                const target = started && k === toSlot;
                const cls = t.kind === "step" ? `ab-a-${ACTOR_CLASS[t.actor || ""] || "unk"}` : t.kind === "end" ? "fs-t-end" : "fs-t-start";
                return (
                  <li key={t.key} style={{ left: k * SLOT, width: SLOT }}>
                    <button
                      type="button"
                      className={`fs-token ${cls} ${t.actor === "人" ? "is-decide" : ""} ${t.actor === "未確認" ? "is-unk" : ""} ${on ? "is-on" : ""} ${started && k < curSlot ? "is-past" : ""} ${target ? "is-target" : ""}`}
                      onClick={() => go(t.scene, true)}
                      aria-current={on ? "step" : undefined}
                      aria-label={t.kind === "step" ? `工程 ${t.number} ${t.title}（${ACTOR_SHORT[t.actor || ""] || t.actor}）ここから再生` : `${t.title} ここから再生`}
                      title={t.kind === "step" ? `${t.number} ${t.title}` : t.title}
                    >
                      <span className="fs-token-in">{t.kind === "step" ? t.number : <Icon name={t.kind === "end" ? "megaphone" : "bolt"} size={16} />}</span>
                    </button>
                    {t.kind === "step" ? (
                      <span className={`fs-token-who ${cls}`} aria-hidden="true">
                        <Icon name={ACTOR_ICON_NAME[t.actor || ""] || "unk"} size={12} />
                      </span>
                    ) : null}
                  </li>
                );
              })}
            </ol>
          </div>
        </div>

        {started ? (
          <div className="fs-caption" key={scene.key} aria-live="polite">
            <p className="fs-lead">
              <span className="fs-lead-ico">
                <Icon name={sceneIcon(scene)} size={18} />
              </span>
              <span className="fs-lead-text">{scene.lead}</span>
              {scene.impl ? <span className={`fs-impl fs-impl-${scene.impl === "実装済" ? "done" : scene.impl === "未確認" ? "unk" : "part"}`}>{IMPL_WORD[scene.impl] || scene.impl}</span> : null}
            </p>
            <h3 className="fs-title">
              {scene.kind === "step" ? <span className="fs-title-no">{scene.number}</span> : null}
              {scene.title}
            </h3>
            {scene.lines.length ? (
              <dl className="fs-lines">
                {scene.lines.map((l, k) => (
                  <div key={`${l.label}-${k}`} className={l.tone ? `fs-line-${l.tone}` : undefined} style={{ ["--fs-i" as string]: k } as CSSProperties}>
                    <dt>{l.label}</dt>
                    <dd>{l.text}</dd>
                  </div>
                ))}
              </dl>
            ) : null}
          </div>
        ) : (
          <div className="fs-poster">
            <button type="button" className="fs-bigplay" onClick={() => go(0, true)}>
              <Icon name="play" size={26} />
              <span>再生する</span>
            </button>
            <p>
              きっかけから最後の報告まで、{stepCount} 工程を約 {secs} 秒で追います。
            </p>
            <ul className="fs-legend" aria-label="色と絵の意味">
              {(["人", "AI", "プログラム", "外部サービス", "未確認"] as const)
                .filter((a) => flow.nodes.some((n) => n.actor === a))
                .map((a) => (
                  <li key={a} className={`ab-a-${ACTOR_CLASS[a]}`}>
                    <Icon name={ACTOR_ICON_NAME[a]} size={14} />
                    {ACTOR_SHORT[a]} {flow.nodes.filter((n) => n.actor === a).length}
                  </li>
                ))}
            </ul>
          </div>
        )}
      </div>

      <div className="fs-controls" role="group" aria-label="再生の操作">
        <button type="button" className="fs-btn" onClick={() => go(idx - 1, playing)} disabled={!started || idx === 0} aria-label="前へ">
          <Icon name="prev" />
        </button>
        <button type="button" className="fs-btn fs-btn-main" onClick={toggle} aria-label={playing ? "一時停止" : done ? "もう一度再生" : "再生"}>
          <Icon name={playing ? "pause" : done ? "replay" : "play"} size={20} />
          <span>{playing ? "一時停止" : done ? "もう一度" : "再生"}</span>
        </button>
        <button type="button" className="fs-btn" onClick={() => go(idx + 1, playing)} disabled={!started || idx >= total - 1} aria-label="次へ">
          <Icon name="skip" />
        </button>
        <div className="fs-speed" role="group" aria-label="速さ">
          {SPEEDS.map((s) => (
            <button key={s} type="button" className={s === speed ? "is-on" : ""} aria-pressed={s === speed} onClick={() => setSpeed(s)}>
              {s}倍
            </button>
          ))}
        </div>
        {started && scene.nodeId && !theater ? (
          <a className="fs-jump" href={`#fm-${scene.nodeId}`} onClick={() => setPlaying(false)}>
            この工程を図で見る
          </a>
        ) : null}
        {reduced ? <span className="fs-note">動きを減らす設定のため、紙芝居のように切り替えます</span> : null}
      </div>
    </section>
  );
}

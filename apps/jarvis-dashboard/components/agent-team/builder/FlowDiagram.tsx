"use client";

import { useEffect, useId, useRef, useState } from "react";

type Variant = "plain" | "normal" | "all";

/**
 * 工程図。Mermaid の文字は Python（agent_builder_prompt.py）で作り済み。ここでは描くだけ。
 * plain（人向け: 平易な工程名・きっかけ・報告の出口）があれば最初はそれを出し、技術の名前の図は切り替えで出す。
 */
export default function FlowDiagram({
  normal,
  all,
  plain,
  onPick,
  picked,
}: {
  normal: string;
  all: string;
  plain?: string;
  /** 図の箱（工程）を押した時。工程の id（n01 など）を渡す */
  onPick?: (nodeId: string) => void;
  picked?: string;
}) {
  const [variant, setVariant] = useState<Variant>(plain ? "plain" : "normal");
  const withReturns = variant === "all";
  const [zoom, setZoom] = useState(1);
  const [error, setError] = useState("");
  const [natural, setNatural] = useState(0);
  /** 枠の幅に収まる倍率（「全体」ボタン用） */
  const [fit, setFit] = useState(1);
  /** 描き直した直後に、最初の工程が見える位置へ枠の中を送る（横に広い図は左上が空白のため） */
  const center = useRef(false);
  const pick = useRef(onPick);
  pick.current = onPick;
  const box = useRef<HTMLDivElement>(null);
  const rid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const src = variant === "all" ? all : variant === "plain" && plain ? plain : normal;

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: "default",
          flowchart: { useMaxWidth: false, htmlLabels: true, curve: "basis", padding: 12, nodeSpacing: 30, rankSpacing: 40 },
        });
        const { svg } = await mermaid.render(`ab-mm-${rid}-${variant}`, src);
        if (cancelled || !box.current) return;
        box.current.innerHTML = svg;
        const el = box.current.querySelector("svg");
        if (el) {
          el.setAttribute("role", "img");
          el.setAttribute(
            "aria-label",
            variant === "plain" ? "工程図（やさしい言葉・報告先つき）" : withReturns ? "工程図（技術の名前・戻りの矢印も表示）" : "工程図（技術の名前・通常の流れだけ）"
          );
          const w = el.viewBox?.baseVal?.width || el.getBoundingClientRect().width;
          setNatural(w);
          el.style.maxWidth = "none";
          // 最初は枠の幅に合わせる。ただし文字が読めない大きさ（スマホで 8 割未満・PC で 6 割未満）までは縮めず、
          // 枠の中を指で動かして見る（全体を見たい時は「全体」）
          const boxW = box.current.clientWidth - 16;
          const f = w > boxW ? Math.max(0.3, +(boxW / w).toFixed(2)) : 1;
          const readable = boxW < 640 ? 0.8 : 0.6;
          setFit(f);
          setZoom(Math.max(f, Math.min(1, readable)));
          center.current = true;
          // 箱（工程）を押せるようにする。Mermaid の箱の id は flowchart-n_<工程id>-<連番>
          el.querySelectorAll<SVGGElement>("g.node").forEach((g) => {
            const m = /flowchart-n_(.+)-\d+$/.exec(g.id || "");
            if (!m || !pick.current) return;
            g.dataset.step = m[1];
            g.setAttribute("tabindex", "0");
            g.setAttribute("role", "button");
            g.style.cursor = "pointer";
            const go = () => pick.current?.(m[1]);
            g.addEventListener("click", go);
            g.addEventListener("keydown", (ev) => {
              if (ev.key === "Enter" || ev.key === " ") {
                ev.preventDefault();
                go();
              }
            });
          });
        }
        setError("");
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [src, rid, variant, withReturns]);

  useEffect(() => {
    box.current?.querySelectorAll<SVGGElement>("g.node[data-step]").forEach((g) => g.classList.toggle("is-picked", g.dataset.step === picked));
  }, [picked, src, natural]);

  useEffect(() => {
    const el = box.current?.querySelector("svg");
    if (el && natural) {
      el.style.width = `${Math.round(natural * zoom)}px`;
      el.style.height = "auto";
      const b = box.current;
      const first = b?.querySelector<SVGGElement>("g.node[data-step]") || b?.querySelector<SVGGElement>("g.node");
      if (b && first && center.current) {
        center.current = false;
        const fr = first.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        b.scrollTo({ left: Math.max(0, b.scrollLeft + fr.left - br.left - (br.width - fr.width) / 2), top: Math.max(0, b.scrollTop + fr.top - br.top - 16) });
      }
    }
  }, [zoom, natural]);

  return (
    <div className="ab-diagram">
      <div className="ab-diagram-bar" role="group" aria-label="図の表示">
        {plain ? (
          <button type="button" className={`ab-btn ${variant === "plain" ? "is-on" : ""}`} aria-pressed={variant === "plain"} onClick={() => setVariant("plain")}>
            やさしい図
          </button>
        ) : null}
        <button type="button" className={`ab-btn ${variant === "normal" ? "is-on" : ""}`} aria-pressed={variant === "normal"} onClick={() => setVariant("normal")}>
          {plain ? "技術の名前で" : "通常の流れだけ"}
        </button>
        <button type="button" className={`ab-btn ${variant === "all" ? "is-on" : ""}`} aria-pressed={variant === "all"} onClick={() => setVariant("all")}>
          {plain ? "技術の名前＋戻り" : "戻りも出す"}
        </button>
        <span className="ab-diagram-zoom">
          {fit < 1 ? (
            <button type="button" className={`ab-btn ${zoom === fit ? "is-on" : ""}`} onClick={() => setZoom(fit)}>
              全体
            </button>
          ) : null}
          <button type="button" className="ab-btn" aria-label="縮小" onClick={() => setZoom((z) => Math.max(0.3, +(z - 0.2).toFixed(2)))}>
            −
          </button>
          <button type="button" className="ab-btn" aria-label="元の大きさ（100%）" onClick={() => setZoom(1)}>
            {Math.round(zoom * 100)}%
          </button>
          <button type="button" className="ab-btn" aria-label="拡大" onClick={() => setZoom((z) => Math.min(2.5, +(z + 0.2).toFixed(2)))}>
            ＋
          </button>
        </span>
      </div>
      <ul className="ab-legend" aria-label="図の見方">
        <li><span className="ab-lg ab-lg-start">▶</span>きっかけ（いつ動き出すか）</li>
        <li><span className="ab-lg ab-lg-report">📣</span>合図・報告の出口（Slack のチャンネル）</li>
        <li><span className="ab-lg-line ab-lg-line-report" />報告 #report</li>
        <li><span className="ab-lg-line ab-lg-line-consult" />相談 #consult</li>
        <li><span className="ab-lg-line ab-lg-line-ops" />異常 #ops</li>
        <li>👤人 ・ 🤖AI ・ ⚙️プログラム ・ 🌐外部サービス ・ ❔未確認</li>
        {withReturns ? <li>点線＝今回のやり直し・太線＝次回の基準へ</li> : null}
      </ul>
      {error ? <p className="meta">図を描けませんでした（{error}）。工程表を見てください。</p> : null}
      {zoom > fit ? <p className="ab-diagram-hint">図は枠より大きいので、指（またはスクロール）で動かせます。全体を見る時は「全体」。</p> : null}
      <div className="ab-diagram-box" ref={box} tabIndex={0} aria-label="工程図。縦・横にスクロールできます" />
      <details className="ab-mm-src">
        <summary>図の元の文字（Mermaid。flow.md に貼れます）</summary>
        <pre>{src}</pre>
      </details>
    </div>
  );
}

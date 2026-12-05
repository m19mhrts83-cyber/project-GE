"use client";

import { useEffect, useId, useRef, useState } from "react";

/** 工程図。Mermaid の文字は Python（agent_builder_prompt.py）で作り済み。ここでは描くだけ */
export default function FlowDiagram({ normal, all }: { normal: string; all: string }) {
  const [withReturns, setWithReturns] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [error, setError] = useState("");
  const [natural, setNatural] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const rid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const src = withReturns ? all : normal;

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
        const { svg } = await mermaid.render(`ab-mm-${rid}-${withReturns ? "a" : "n"}`, src);
        if (cancelled || !box.current) return;
        box.current.innerHTML = svg;
        const el = box.current.querySelector("svg");
        if (el) {
          el.setAttribute("role", "img");
          el.setAttribute("aria-label", withReturns ? "工程図（戻りの矢印も表示）" : "工程図（通常の流れだけ）");
          const w = el.viewBox?.baseVal?.width || el.getBoundingClientRect().width;
          setNatural(w);
          el.style.maxWidth = "none";
          // 最初は枠の幅に合わせる（スマホで全体が見える）。拡大は＋で
          const boxW = box.current.clientWidth - 16;
          if (w > boxW) setZoom(Math.max(0.3, +(boxW / w).toFixed(2)));
          else setZoom(1);
        }
        setError("");
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [src, rid, withReturns]);

  useEffect(() => {
    const el = box.current?.querySelector("svg");
    if (el && natural) {
      el.style.width = `${Math.round(natural * zoom)}px`;
      el.style.height = "auto";
    }
  }, [zoom, natural]);

  return (
    <div className="ab-diagram">
      <div className="ab-diagram-bar" role="group" aria-label="図の表示">
        <button type="button" className={`ab-btn ${!withReturns ? "is-on" : ""}`} aria-pressed={!withReturns} onClick={() => setWithReturns(false)}>
          通常の流れだけ
        </button>
        <button type="button" className={`ab-btn ${withReturns ? "is-on" : ""}`} aria-pressed={withReturns} onClick={() => setWithReturns(true)}>
          戻りも出す
        </button>
        <span className="ab-diagram-zoom">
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
      <p className="meta ab-diagram-legend">
        👤人 ・ 🤖AI ・ ⚙️プログラム ・ 🌐外部サービス ・ ❔未確認
        {withReturns ? "　／　点線＝今回のやり直し・太線＝次回の基準へ" : ""}
      </p>
      {error ? <p className="meta">図を描けませんでした（{error}）。工程表を見てください。</p> : null}
      <div className="ab-diagram-box" ref={box} tabIndex={0} aria-label="工程図。横にスクロールできます" />
      <details className="ab-mm-src">
        <summary>図の元の文字（Mermaid。flow.md に貼れます）</summary>
        <pre>{src}</pre>
      </details>
    </div>
  );
}

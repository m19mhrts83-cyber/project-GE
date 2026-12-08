"use client";

import { useState } from "react";

export type FlowPoint = {
  label: string;
  in: number | null;
  done: number | null;
  canceled: number | null;
  open: number | null;
  partial?: boolean;
};

/**
 * 仕事の流れ（週ごとのイン・アウト）。イン（紫）とアウト（緑＝済み、斜線＝取りやめ）の棒を週ごとに並べる。
 * 軸は1本（件数）。残数は別のグラフ（KpiSpark）で出す。押した週の値を上の読み取り欄に出す。
 */
export default function FlowChart({ points, caption }: { points: FlowPoint[]; caption?: string }) {
  const lastIdx = (() => {
    for (let i = points.length - 1; i >= 0; i--) if (points[i].in != null) return i;
    return points.length - 1;
  })();
  const [sel, setSel] = useState(lastIdx);
  const W = 320;
  const H = 120;
  const L = 22;
  const R = 4;
  const T = 8;
  const B = 18;
  const max = Math.max(1, ...points.map((p) => Math.max(p.in ?? 0, (p.done ?? 0) + (p.canceled ?? 0))));
  const slot = (W - L - R) / Math.max(points.length, 1);
  const bw = Math.max(3, Math.min(12, slot / 2 - 3));
  const y = (v: number) => T + (1 - v / max) * (H - T - B);
  const base = H - B;
  const p = points[sel];
  const fmt = (v: number | null) => (v == null ? "—" : String(v));
  const ticks = [0, Math.round(max / 2), max].filter((v, i, a) => a.indexOf(v) === i);

  return (
    <figure className="kpi-flow-chart">
      <div className="kpi-spark-read" aria-live="polite">
        <span className="kpi-spark-read-date">
          {p?.label}
          {p?.partial ? "（途中）" : ""}
        </span>
        {p && p.in != null ? (
          <strong>
            イン {fmt(p.in)}・アウト {fmt((p.done ?? 0) + (p.canceled ?? 0))}（済 {fmt(p.done)}・取りやめ {p.canceled == null ? "記録前" : p.canceled}）・残 {fmt(p.open)}
          </strong>
        ) : (
          <strong>記録なし</strong>
        )}
      </div>
      <div className="kpi-flow-legend" aria-hidden="true">
        <span>
          <i className="sw-in" />
          イン（増えた）
        </span>
        <span>
          <i className="sw-done" />
          アウト・済み
        </span>
        <span>
          <i className="sw-cancel" />
          アウト・取りやめ
        </span>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${caption || "週ごとのイン・アウト"}: ${points
          .map((q) => `${q.label} イン ${fmt(q.in)} アウト ${q.in == null ? "—" : (q.done ?? 0) + (q.canceled ?? 0)}`)
          .join("、")}`}
        onPointerLeave={(e) => {
          if (e.pointerType === "mouse") setSel(lastIdx);
        }}
      >
        <defs>
          <pattern id="kpi-flow-hatch" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="4" height="4" className="kpi-flow-hatch-bg" />
            <line x1="0" y1="0" x2="0" y2="4" className="kpi-flow-hatch-line" />
          </pattern>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line className="kpi-flow-gridline" x1={L} x2={W - R} y1={y(t)} y2={y(t)} />
            <text className="kpi-flow-tick" x={L - 4} y={y(t) + 3} textAnchor="end">
              {t}
            </text>
          </g>
        ))}
        {points.map((q, i) => {
          const cx = L + slot * i + slot / 2;
          const outDone = q.done ?? 0;
          const outCancel = q.canceled ?? 0;
          return (
            <g key={q.label} className={i === sel ? "is-sel" : undefined} opacity={q.partial ? 0.6 : 1}>
              {i === sel ? <rect className="kpi-flow-selband" x={L + slot * i} y={T - 4} width={slot} height={base - T + 4} /> : null}
              {q.in != null ? (
                <>
                  <rect className="kpi-flow-in" x={cx - bw - 1} y={y(q.in)} width={bw} height={Math.max(0, base - y(q.in))} rx="2" />
                  <rect className="kpi-flow-done" x={cx + 1} y={y(outDone)} width={bw} height={Math.max(0, base - y(outDone))} rx="2" />
                  {outCancel > 0 ? (
                    <rect
                      fill="url(#kpi-flow-hatch)"
                      className="kpi-flow-cancel"
                      x={cx + 1}
                      y={y(outDone + outCancel)}
                      width={bw}
                      height={Math.max(0, y(outDone) - y(outDone + outCancel) - 1)}
                      rx="2"
                    />
                  ) : null}
                </>
              ) : null}
              {i % 2 === points.length % 2 || i === points.length - 1 ? (
                <text className="kpi-flow-tick" x={cx} y={H - 4} textAnchor="middle">
                  {q.label}
                </text>
              ) : null}
              <rect
                className="kpi-spark-hit"
                x={L + slot * i}
                y={0}
                width={slot}
                height={H}
                onPointerEnter={(e) => {
                  if (e.pointerType === "mouse") setSel(i);
                }}
                onClick={() => setSel(i)}
              />
            </g>
          );
        })}
        <line className="kpi-flow-base" x1={L} x2={W - R} y1={base} y2={base} />
      </svg>
      {caption ? <figcaption>{caption}（棒を押すと値）</figcaption> : null}
    </figure>
  );
}

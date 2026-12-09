"use client";

import { useState } from "react";

/**
 * KPI カードの推移（アイテム376）。最新の点を強調して値を書き、目標線（点線）を引く。
 * ホバー・タップした点の「日付: 値」を上の読み取り欄に出す（タッチでも読める）。1点以下は呼ばない。
 */
export default function KpiSpark({
  values,
  labels,
  texts,
  goal,
  goalText,
  better,
  caption,
}: {
  values: (number | null)[];
  /** 各点の見出し（日付・週） */
  labels: string[];
  /** 各点の値の文字（単位つき） */
  texts: string[];
  goal: number | null;
  goalText: string | null;
  better?: "up" | "down";
  caption?: string;
}) {
  const pts = values
    .map((v, i) => (v != null && Number.isFinite(v) ? { v, i } : null))
    .filter((p): p is { v: number; i: number } => p != null);
  const lastIdx = pts[pts.length - 1].i;
  const [sel, setSel] = useState<number>(lastIdx);

  const W = 300;
  const H = 96;
  const L = 8;
  const R = 8;
  const T = 18;
  const B = 10;
  const scale = goal != null ? [...pts.map((p) => p.v), goal] : pts.map((p) => p.v);
  let min = Math.min(...scale);
  let max = Math.max(...scale);
  if (max === min) {
    max += 1;
    min -= 1;
  }
  const pad = (max - min) * 0.08;
  min -= pad;
  max += pad;
  const step = values.length > 1 ? (W - L - R) / (values.length - 1) : 0;
  const x = (i: number) => L + i * step;
  const y = (v: number) => T + (1 - (v - min) / (max - min)) * (H - T - B);
  const last = pts[pts.length - 1];
  const selPt = pts.find((p) => p.i === sel) || last;
  const lastLabelX = Math.min(Math.max(x(last.i), 40), W - 40);

  return (
    <figure className="kpi-spark">
      <div className="kpi-spark-read" aria-live="polite">
        <span className="kpi-spark-read-date">{labels[selPt.i] || ""}</span>
        <strong>{texts[selPt.i]}</strong>
        {selPt.i === lastIdx ? <span className="kpi-spark-read-tag">最新</span> : null}
        <span className="kpi-spark-legend">
          {goal != null ? (
            <span className="kpi-spark-legend-goal">
              <i aria-hidden="true" />
              目標 {goalText}
            </span>
          ) : null}
          {better ? <span className="kpi-spark-dir">{better === "up" ? "↑ 上が良い" : "↓ 下が良い"}</span> : null}
        </span>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${caption || "推移"}: ${pts.map((p) => `${labels[p.i] || ""} ${texts[p.i]}`).join("、")}`}
        // タッチは指を離すと pointerleave が来るので、マウスの時だけ最新へ戻す（タップした点の値を残す）
        onPointerLeave={(e) => {
          if (e.pointerType === "mouse") setSel(lastIdx);
        }}
      >
        {goal != null ? (
          <>
            <line className="kpi-spark-goal" x1={L} x2={W - R} y1={y(goal)} y2={y(goal)} />
          </>
        ) : null}
        <polyline className="kpi-spark-line" points={pts.map((p) => `${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ")} />
        {pts.map((p) => (
          <circle key={`d${p.i}`} className="kpi-spark-dot" cx={x(p.i)} cy={y(p.v)} r="2.5" />
        ))}
        {selPt.i !== lastIdx ? <circle className="kpi-spark-sel" cx={x(selPt.i)} cy={y(selPt.v)} r="5" /> : null}
        <circle className="kpi-spark-last" cx={x(last.i)} cy={y(last.v)} r="6" />
        <text className="kpi-spark-last-label" x={lastLabelX} y={Math.max(12, y(last.v) - 10)} textAnchor="middle">
          {texts[last.i]}
        </text>
        {pts.map((p) => (
          <rect
            key={`h${p.i}`}
            className="kpi-spark-hit"
            x={x(p.i) - Math.max(step / 2, 10)}
            y={0}
            width={Math.max(step, 20)}
            height={H}
            onPointerEnter={(e) => {
              if (e.pointerType === "mouse") setSel(p.i);
            }}
            onClick={() => setSel(p.i)}
          />
        ))}
      </svg>
      {caption ? <figcaption>{caption}（点を押すと値）</figcaption> : null}
    </figure>
  );
}

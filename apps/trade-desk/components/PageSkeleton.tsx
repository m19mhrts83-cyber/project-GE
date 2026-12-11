/** 読み込み中の骨組み。app/**\/loading.tsx から使う（データは読まない） */

import type { CSSProperties, ReactNode } from "react";
import Shell from "@/components/Shell";
import styles from "@/components/PageSkeleton.module.css";

export function Bar({
  w = "100%",
  h = 12,
  style,
}: {
  w?: number | string;
  h?: number;
  style?: CSSProperties;
}) {
  return (
    <span
      className={styles.bar}
      style={{ width: w, height: h, ...style }}
      aria-hidden
    />
  );
}

/** 本文の行。最後の行は短くする */
export function Lines({ n = 2 }: { n?: number }) {
  return (
    <>
      {Array.from({ length: n }, (_, i) => (
        <Bar
          key={i}
          w={i === n - 1 ? "62%" : "100%"}
          style={{ marginTop: 10 }}
        />
      ))}
    </>
  );
}

export function SkeletonCard({
  lines = 0,
  children,
  style,
}: {
  lines?: number;
  children?: ReactNode;
  style?: CSSProperties;
}) {
  return (
    <div className="card" style={style}>
      <Bar w="45%" h={16} />
      {lines ? <Lines n={lines} /> : null}
      {children}
    </div>
  );
}

export function SkeletonPills({
  widths,
  style,
}: {
  widths: number[];
  style?: CSSProperties;
}) {
  return (
    <div className={styles.pills} style={style}>
      {widths.map((w, i) => (
        <Bar key={i} w={w} h={34} />
      ))}
    </div>
  );
}

/** 横に並ぶ数字カード */
export function SkeletonStats({ n = 3 }: { n?: number }) {
  return (
    <div className="mq-dual" style={{ marginTop: 12 }}>
      {Array.from({ length: n }, (_, i) => (
        <div className="card" key={i}>
          <Bar w="50%" />
          <Bar w="70%" h={20} style={{ marginTop: 12 }} />
          <Lines n={1} />
        </div>
      ))}
    </div>
  );
}

export function SkeletonTable({
  rows = 5,
  cols = 2,
}: {
  rows?: number;
  cols?: number;
}) {
  return (
    <div className={styles.table} aria-hidden>
      {Array.from({ length: rows }, (_, r) => (
        <div
          className={styles.row}
          key={r}
          style={{ "--cols": cols } as CSSProperties}
        >
          {Array.from({ length: cols + 1 }, (_, c) => (
            <Bar key={c} h={r === 0 ? 10 : 14} />
          ))}
        </div>
      ))}
    </div>
  );
}

const CHART_BARS = [38, 52, 45, 60, 56, 70, 64, 78, 72, 86, 80, 92];

export function SkeletonChart({ height = 150 }: { height?: number }) {
  return (
    <div className={styles.chart} style={{ height }} aria-hidden>
      {CHART_BARS.map((p, i) => (
        <Bar key={i} h={Math.round((height * p) / 100)} />
      ))}
    </div>
  );
}

/** サイドバー込みの外枠。メールは読み込み後に出る */
export default function PageSkeleton({
  active,
  children,
}: {
  active: string;
  children: ReactNode;
}) {
  return (
    <Shell active={active} email={null}>
      <p className={`meta ${styles.status}`} role="status">
        読み込み中…
      </p>
      {children}
    </Shell>
  );
}

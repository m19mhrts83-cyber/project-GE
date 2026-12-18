"use client";

import { useState } from "react";

export type UrgentItem = {
  key: string;
  title: string;
  detail: string;
  href: string;
};

/**
 * 締切が迫った本人作業を1件ずつ大きく出す。「次へ」は表示を送るだけで何も書き換えない。
 * 件数が0なら呼び出し側で出さない。
 */
export default function HomeUrgentCard({ items }: { items: UrgentItem[] }) {
  const [index, setIndex] = useState(0);
  const count = items.length;
  if (count === 0) return null;
  const at = index % count;
  const current = items[at];
  const next = count > 1 ? items[(at + 1) % count] : null;

  return (
    <section className="hq-urgent card" aria-label="締切が近い作業">
      <div className="hq-band-head">
        <h2 className="hq-band-title">締切が近い作業</h2>
        <p className="hq-band-sub">
          {at + 1} / {count}
        </p>
      </div>
      <div aria-live="polite">
        <p className="hq-urgent-title">{current.title}</p>
        <p className="meta hq-urgent-detail">{current.detail}</p>
        <div className="hq-actions">
          <a className="btn primary hq-tap" href={current.href}>
            開いて対応する
          </a>
          {next ? (
            <button
              type="button"
              className="btn hq-tap"
              onClick={() => setIndex(at + 1)}
            >
              次へ
            </button>
          ) : null}
        </div>
        {next ? <p className="meta hq-urgent-next">次：{next.title}</p> : null}
      </div>
    </section>
  );
}

"use client";

import { useState, type ReactNode } from "react";
import { LEVEL_LABEL, type HomeLevel } from "@/lib/homeLevels";

export type NowItem = {
  key: string;
  href: string;
  external?: boolean;
  level: HomeLevel;
  title: string;
  detail: string;
  reason: string;
  urgent?: boolean;
};

const ext = (it: NowItem) =>
  it.external ? { target: "_blank", rel: "noopener noreferrer" } : {};

/**
 * 「今やること」を1件ずつ大きく出す。「次へ」は表示を送るだけで、何も書き換えない。
 * 全件は下の「一覧を見る」で開く。
 */
export default function HomeNowCard({
  items,
  capped,
  failed,
  notices,
}: {
  items: NowItem[];
  capped: boolean;
  failed: boolean;
  /** 同じカードの中に並べる運用のお知らせ（サーバー側で作る） */
  notices?: ReactNode;
}) {
  const [index, setIndex] = useState(0);
  const count = items.length;
  const at = count ? index % count : 0;
  const current = items[at];
  const next = count > 1 ? items[(at + 1) % count] : null;
  const total = `${count}件${capped ? "以上" : ""}`;

  return (
    <section
      className={`today-queue home-now${current?.urgent ? " is-urgent" : ""}`}
      aria-label="今やること"
    >
      <div className="today-queue-head">
        <h2 className="today-queue-title">今やること</h2>
        <p className="today-queue-sub">
          残り <b className="home-now-count">{total}</b>
        </p>
      </div>

      {failed ? (
        <p className="home-now-error" role="alert">
          一部を読み込めませんでした。件数は実際より少ない可能性があります。
        </p>
      ) : null}

      {!current ? (
        failed ? null : (
          <p className="empty" style={{ margin: 0 }}>
            手を動かす案件はありません（未対応の連絡も、期限が迫る見張りもなし）。
            新しい連絡や異常が出ると、ここに並びます。気になる時は「状況ウォッチ」へ。
          </p>
        )
      ) : (
        <>
          <div className="home-now-one" aria-live="polite">
            <p className="home-now-meta">
              <span className={`home-now-tag level-${current.level}`}>
                <span className="lvl">
                  {current.urgent ? "締切" : LEVEL_LABEL[current.level]}
                </span>
              </span>
              <span>
                {at + 1} / {count}
              </span>
            </p>
            <h3 className="home-now-title">{current.title}</h3>
            {current.detail ? (
              <p className="home-now-detail">{current.detail}</p>
            ) : null}
            <p className="home-now-reason">{current.reason}</p>
            <div className="home-now-actions">
              <a className="btn primary" href={current.href} {...ext(current)}>
                開いて対応する
              </a>
              {next ? (
                <button type="button" className="btn" onClick={() => setIndex(at + 1)}>
                  次へ
                </button>
              ) : null}
            </div>
          </div>
          {next ? <p className="home-now-next">次：{next.title}</p> : null}

          <details className="home-now-all">
            <summary>一覧を見る（{total}）</summary>
            <ul className="today-queue-list">
              {items.map((it) => (
                <li key={it.key}>
                  <a
                    href={it.href}
                    className={`today-queue-item level-${it.level}`}
                    {...ext(it)}
                  >
                    <span className="lvl">
                      {it.urgent ? "締切" : LEVEL_LABEL[it.level]}
                    </span>
                    <span className="today-queue-main">
                      <strong>{it.title}</strong>
                      <span className="today-queue-detail">
                        {it.urgent ? `${it.reason} · ${it.detail}` : it.detail}
                      </span>
                    </span>
                    <span className="mail-chevron" aria-hidden>
                      ›
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          </details>
        </>
      )}

      {notices ? <div className="home-now-notices">{notices}</div> : null}

      <div className="today-queue-links">
        <a href="/queue" className="home-more">
          処理キュー →
        </a>
        <a href="/partner" className="home-more">
          パートナー →
        </a>
        <a href="/situation" className="home-more">
          状況ウォッチ →
        </a>
      </div>
    </section>
  );
}

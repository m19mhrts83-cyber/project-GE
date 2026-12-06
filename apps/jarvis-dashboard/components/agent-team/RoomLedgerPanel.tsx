"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ledgerDate, prUrl, type RoomLedger } from "@/lib/agentRoomLedger";
import { useBuilderWords } from "@/components/agent-team/builder/words";

const HASH = /^#room-ledger-(\d00)$/;

/**
 * 室ごとの台帳（仕様・設計の変更の履歴）。組織図の室の「台帳」を押すと、ここがその室に切り替わる（#room-ledger-<室>）。
 * 元は各社員の flow.json の review_log と registry の段階の変化（週1で自動生成。手で書かない）。
 */
export default function RoomLedgerPanel({ ledger }: { ledger: RoomLedger }) {
  const words = useBuilderWords();
  const rooms = ledger.rooms;
  const [sel, setSel] = useState<string>(rooms.find((r) => r.counts.rows > 0)?.id || rooms[0]?.id || "");

  useEffect(() => {
    const pick = () => {
      const m = HASH.exec(window.location.hash);
      if (m && rooms.some((r) => r.id === m[1])) setSel(m[1]);
    };
    pick();
    window.addEventListener("hashchange", pick);
    return () => window.removeEventListener("hashchange", pick);
  }, [rooms]);

  const room = rooms.find((r) => r.id === sel);
  return (
    <section className="home-section rl" id="room-ledger" aria-label="室の台帳">
      <div className="home-section-head">
        <h2 style={{ fontSize: "1.08rem", margin: 0 }}>室の台帳（設計の変更の履歴）</h2>
        <span className="meta">
          {ledger.counts.rows}行・欠け {ledger.counts.missing}
        </span>
      </div>
      <p className="meta rl-note">
        設計を変えたら、その社員の flow.json の review_log に1行（何を・誰の決定で・なぜ）。台帳は{words.rebuild}作り直します（手で書かない）。
      </p>
      <div className="rl-tabs" role="tablist" aria-label="室を選ぶ">
        {rooms.map((r) => (
          <button
            key={r.id}
            id={`room-ledger-${r.id}`}
            type="button"
            role="tab"
            aria-selected={r.id === sel}
            className={`rl-tab ${r.id === sel ? "is-on" : ""} ${r.stopped ? "is-stopped" : ""}`}
            onClick={() => setSel(r.id)}
          >
            <span className="rl-tab-id">{r.id}</span>
            <span className="rl-tab-n">{r.counts.rows}</span>
            {r.counts.missing ? <span className="rl-tab-miss" title="欠けている行">欠{r.counts.missing}</span> : null}
          </button>
        ))}
      </div>
      {room ? (
        <div className="rl-body" role="tabpanel">
          <h3 className="rl-h">
            {room.id} {room.name}
          </h3>
          <p className="meta rl-watch">
            見る人: {room.watcher}・見直し {room.counts.review}・段階の変化 {room.counts.stage}
            {room.stopped ? "・点検は対象外" : `・欠けている行 ${room.counts.missing}`}
          </p>
          {room.missing.length ? (
            <div className="rl-miss">
              <strong>欠けている行（review_log に足す）</strong>
              <ul>
                {room.missing.map((m, k) => (
                  <li key={`${m.member}-${k}`}>
                    <Link href={`/agent-team/${m.member}#ai-history`}>
                      {m.member} {m.member_name}
                    </Link>
                    ・{m.date || "日付なし"}
                    {m.change ? `「${m.change}」` : ""}: {m.lack.join("・")} が無い
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {room.hidden.length ? (
            <p className="meta">公開リポに出せない語が混ざっていて出さなかった行: {room.hidden.map((h) => `${h.member}（${h.date}）`).join("・")}</p>
          ) : null}
          {room.unreadable.length ? (
            <p className="meta">読めない flow.json: {room.unreadable.map((u) => u.member).join("・")}（履歴が無いのではなく、読めていない）</p>
          ) : null}
          {room.rows.length ? (
            <ol className="rl-rows">
              {room.rows.map((r, k) => {
                const url = prUrl(ledger.repo_url, r.pr);
                return (
                  <li key={`${r.member}-${r.date}-${k}`} className={`rl-row rl-${r.kind}`}>
                    <div className="rl-row-top">
                      <span className="rl-date">{ledgerDate(r)}</span>
                      <Link className="rl-who" href={`/agent-team/${r.member}#ai-history`}>
                        {r.member} {r.member_name}
                      </Link>
                      {url ? (
                        <a className="rl-pr" href={url} target="_blank" rel="noopener noreferrer">
                          #{r.pr} ↗
                        </a>
                      ) : null}
                    </div>
                    <p className="rl-change">{r.change}</p>
                    <dl className="rl-meta">
                      <dt>誰の決定</dt>
                      <dd className={!r.decided_by && r.kind === "review" ? "is-missing" : ""}>{r.decided_by || (r.kind === "stage" ? "（registry の記録）" : "未記入")}</dd>
                      <dt>なぜ</dt>
                      <dd className={!r.why && r.kind === "review" ? "is-missing" : ""}>{r.why || (r.kind === "stage" ? "—" : "未記入")}</dd>
                    </dl>
                  </li>
                );
              })}
            </ol>
          ) : (
            <p className="meta">まだ行はありません。</p>
          )}
        </div>
      ) : null}
    </section>
  );
}

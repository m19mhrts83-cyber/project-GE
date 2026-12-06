"use client";

import Link from "next/link";
import { chronicleMonths, chronicleStats, isRankUp, prUrl, ledgerDate, type RoomLedger } from "@/lib/agentRoomLedger";

const OPEN_MONTHS = 3; // 直近の何か月を開いておくか

/**
 * 年代記（2026-12-06 松野さん）: エージェントチームの歴史を、全室の台帳の行から古い順・月ごとに並べる。
 * 新しい記録は作らない・AI は呼ばない（台帳 data/agentRoomLedger.json の並べ替えと数えるだけ）。
 * 一番下に置き、直近の数か月だけ開く。段階が上がった出来事（格上げ）は印で目立たせる。
 */
export default function ChroniclePanel({ ledger }: { ledger: RoomLedger }) {
  const months = chronicleMonths(ledger);
  const stats = chronicleStats(ledger);
  if (!stats || !months.length) return null;
  return (
    <section className="home-section ch" id="chronicle" aria-labelledby="ch-h">
      <div className="home-section-head">
        <h2 id="ch-h" style={{ fontSize: "1.08rem", margin: 0 }}>年代記（チームの歴史）</h2>
        <span className="meta">
          {stats.first} 〜 {stats.last}
        </span>
      </div>
      <dl className="ch-stats">
        <div>
          <dt>始めてから</dt>
          <dd>
            <strong>{stats.days}</strong>日
          </dd>
        </div>
        <div>
          <dt>社員</dt>
          <dd>
            <strong>{stats.members}</strong>人
          </dd>
        </div>
        <div>
          <dt>格上げ</dt>
          <dd>
            <strong>{stats.ups}</strong>回
          </dd>
        </div>
        <div>
          <dt>見直し</dt>
          <dd>
            <strong>{stats.reviews}</strong>回
          </dd>
        </div>
      </dl>
      <p className="meta ch-note">室の台帳の行を、古い順に並べただけです（新しく書いた物ではありません）。★は段階が上がった出来事。</p>
      {months.map((m, i) => (
        <details key={m.month} className="ch-month" open={i >= months.length - OPEN_MONTHS}>
          <summary>
            <span className="ch-month-name">{m.month.replace("-", "年")}月</span>
            <span className="meta">
              {m.rows.length}件{m.ups ? `・格上げ ${m.ups}` : ""}
            </span>
          </summary>
          <ol className="ch-rows">
            {m.rows.map((r, k) => {
              const up = isRankUp(r);
              const url = prUrl(ledger.repo_url, r.pr);
              return (
                <li key={`${r.member}-${r.date}-${k}`} className={`ch-row ${up ? "is-up" : ""}`}>
                  <div className="ch-row-top">
                    <span className="ch-date">{ledgerDate(r)}</span>
                    {up ? <span className="ch-up" title="段階が上がった">★ 格上げ</span> : null}
                    <span className="ch-room">{r.room} 室</span>
                    <Link className="ch-who" href={`/agent-team/${r.member}#ai-history`}>
                      {r.member} {r.member_name}
                    </Link>
                    {url ? (
                      <a className="ch-pr" href={url} target="_blank" rel="noopener noreferrer">
                        #{r.pr} ↗
                      </a>
                    ) : null}
                  </div>
                  <p className="ch-change">{r.change}</p>
                  <p className="meta ch-by">誰の決定: {r.decided_by || (r.kind === "stage" ? "（registry の記録）" : "未記入")}</p>
                </li>
              );
            })}
          </ol>
        </details>
      ))}
    </section>
  );
}

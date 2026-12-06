"use client";

import Link from "next/link";
import { useState } from "react";

/**
 * 今週の変化（毎週の進捗確認を1か所で・2026-12-06 松野さん）。
 * 新しく作った社員・格上げ・止めた物・工程が書けた社員を週ごとに出す。前の週へ戻れる。
 * 元: data/agentTeamChanges.json（scripts/agent_team_weekly_changes.py が registry の Git の履歴から数える。AI は呼ばない）
 */

export type WeeklyChange = {
  kind: "created" | "up" | "down" | "stopped" | "resumed" | "removed";
  id: string;
  name: string;
  from: string;
  to: string;
  reason?: string;
};
export type WeeklyChangeWeek = {
  week_start: string;
  week_end: string;
  counts: Record<string, number>;
  changes: WeeklyChange[];
  flow_added: { id: string; name: string }[];
  total: number;
};

const STATUS_PLAIN: Record<string, string> = {
  運用: "動いている",
  運用確認: "試運転中",
  設計中: "作っている途中",
  候補: "まだ案",
  停止: "止めている",
};
const KIND: Record<WeeklyChange["kind"], { label: string; tone: string }> = {
  created: { label: "新しく作った", tone: "new" },
  up: { label: "格上げ", tone: "up" },
  resumed: { label: "再開", tone: "up" },
  down: { label: "格下げ", tone: "stop" },
  stopped: { label: "止めた", tone: "stop" },
  removed: { label: "登録から外した", tone: "stop" },
};
const md = (s: string) => `${Number(s.slice(5, 7))}/${Number(s.slice(8, 10))}`;
const plain = (st: string) => STATUS_PLAIN[st] || st;

export default function WeeklyChangesPanel({ weeks, source }: { weeks: WeeklyChangeWeek[]; source?: string }) {
  const [i, setI] = useState(0);
  if (!weeks.length) {
    return (
      <section className="card wc" aria-labelledby="wc-h">
        <h2 id="wc-h">今週の変化</h2>
        <p className="meta">まだ記録がありません（土曜の同期で作られます）。</p>
      </section>
    );
  }
  const w = weeks[Math.min(i, weeks.length - 1)];
  const c = w.counts;
  const kpis = [
    { label: "新しく作った", n: c.created || 0, tone: "new" },
    { label: "格上げ", n: (c.up || 0) + (c.resumed || 0), tone: "up" },
    { label: "止めた・格下げ", n: (c.stopped || 0) + (c.down || 0) + (c.removed || 0), tone: "stop" },
    { label: "工程が書けた", n: c.flow_added || 0, tone: "flow" },
  ];
  const quiet = !w.changes.length && !w.flow_added.length;
  return (
    <section className="card wc" aria-labelledby="wc-h">
      <header className="wc-head">
        <h2 id="wc-h">{i === 0 ? "今週の変化" : "その週の変化"}</h2>
        <span className="wc-range">
          {md(w.week_start)}〜{md(w.week_end)}
          {i === 0 ? "（今週）" : ""}・社員 {w.total} 人
        </span>
        <span className="wc-nav">
          <button type="button" className="ab-btn" onClick={() => setI((v) => Math.min(weeks.length - 1, v + 1))} disabled={i >= weeks.length - 1}>
            <span aria-hidden="true">◀ </span>前の週
          </button>
          <button type="button" className="ab-btn" onClick={() => setI((v) => Math.max(0, v - 1))} disabled={i === 0}>
            次の週<span aria-hidden="true"> ▶</span>
          </button>
        </span>
      </header>
      <dl className="wc-kpis">
        {kpis.map((k) => (
          <div key={k.label} className={k.n ? `wc-kpi wc-tone-${k.tone}` : "wc-kpi is-zero"}>
            <dt>{k.label}</dt>
            <dd>
              <b>{k.n}</b>
              <small>人</small>
            </dd>
          </div>
        ))}
      </dl>
      {quiet ? (
        <p className="wc-quiet">この週は変化なし（新しく作った社員・状態の変更・工程の追加はありません）。</p>
      ) : (
        <ul className="wc-list">
          {w.changes.map((ch) => (
            <li key={`${ch.kind}-${ch.id}`}>
              <span className={`wc-tag wc-tone-${KIND[ch.kind].tone}`}>{KIND[ch.kind].label}</span>
              {ch.kind === "removed" ? (
                <b>
                  {ch.id} {ch.name}
                </b>
              ) : (
                <Link href={`/agent-team/${ch.id}`}>
                  <b>
                    {ch.id} {ch.name}
                  </b>
                </Link>
              )}
              <span className="wc-move">
                {ch.kind === "created"
                  ? `今は「${plain(ch.to)}」`
                  : ch.kind === "removed"
                    ? `${plain(ch.from)} → 登録なし`
                    : `${plain(ch.from)} → ${plain(ch.to)}`}
                {ch.reason ? `（${ch.reason}）` : ""}
              </span>
            </li>
          ))}
          {w.flow_added.length ? (
            <li>
              <span className="wc-tag wc-tone-flow">工程が書けた</span>
              {w.flow_added.length <= 3 ? (
                <span className="wc-flow-inline">
                  {w.flow_added.map((f) => (
                    <Link key={f.id} href={`/agent-team/${f.id}`}>
                      <b>
                        {f.id} {f.name}
                      </b>
                    </Link>
                  ))}
                </span>
              ) : (
                <details className="wc-flow">
                  <summary>
                    <b>
                      {w.flow_added[0].id} {w.flow_added[0].name} ほか {w.flow_added.length - 1} 人
                    </b>
                    <span className="wc-move">仕事の流れの図が見られるようになった</span>
                  </summary>
                  <p>
                    {w.flow_added.map((f) => (
                      <Link key={f.id} href={`/agent-team/${f.id}`}>
                        {f.id} {f.name}
                      </Link>
                    ))}
                  </p>
                </details>
              )}
            </li>
          ) : null}
        </ul>
      )}
      <p className="wc-foot">
        <a href="#activity">今週だれが働いたか・手を入れる所は「動きと成績」へ →</a>
        {source ? <span title={source}>数え方: 社員の登録の履歴から週ごとの差（月曜〜日曜）</span> : null}
      </p>
    </section>
  );
}

"use client";

import Link from "next/link";
import { useState } from "react";
import { KIND_LABEL, STATE_LABEL, jobCount, visibleGenres, type AgentAutomation } from "@/lib/agentAutomation";

/** 自動化の取り組み: 本数 → 互助会の一覧へのリンク → 分野ごとの全部の一覧（押して開く） */
export default function AutomationPanel({ data }: { data: AgentAutomation }) {
  const [sharedOnly, setSharedOnly] = useState(false);
  const { snapshot: s, share, genres } = data;
  const all = genres.flatMap((g) => g.items);
  const sharedCount = all.filter((i) => i.shared).length;
  const shown = visibleGenres(genres, sharedOnly);
  return (
    <section className="card aa" aria-labelledby="aa-auto-title">
      <h2 id="aa-auto-title">自動化の取り組み</h2>
      <div className="aa-total">
        <b>
          {s.total}
          <small>本</small>
        </b>
        <p>
          動いている自動実行（大家業以外も含む・{s.at} の記録）
          <span>
            {Object.entries(s.by_place)
              .map(([k, v]) => `${k} ${v}`)
              .join("・")}
          </span>
          <span>
            正常 {s.by_state.green}・様子見 {s.by_state.yellow}・失敗 {s.by_state.red}・判定できない {s.by_state.white}
          </span>
          <Link href="/schedule-watch">いまの状態を「定時の見張り」で見る</Link>
        </p>
      </div>
      <div className="aa-share">
        <strong>互助会に共有する一覧</strong>
        <p>
          大家業を中心に {sharedCount}件へ絞った版です。下の一覧で「共有」の印がある物が載っています。
        </p>
        <a className="aa-btn" href={share.url} target="_blank" rel="noreferrer">
          {share.title}を開く
        </a>
        {share.link_note ? <p className="meta">{share.link_note}</p> : null}
      </div>
      <h3>
        やっていること {all.length}件 <small>自動実行 {jobCount(all)}本の分。分野を押すと開きます</small>
      </h3>
      <div className="aa-filter" role="group" aria-label="一覧の絞り込み">
        <button type="button" aria-pressed={!sharedOnly} onClick={() => setSharedOnly(false)}>
          全部 {all.length}
        </button>
        <button type="button" aria-pressed={sharedOnly} onClick={() => setSharedOnly(true)}>
          共有する物だけ {sharedCount}
        </button>
      </div>
      {shown.map((g) => (
        <details key={g.id} className="aa-genre">
          <summary>
            <strong>{g.title}</strong>
            <span className="aa-genre-n">
              {g.items.length}件・自動実行 {jobCount(g.items)}本
            </span>
            <span className="aa-genre-s">{g.summary}</span>
          </summary>
          <ul className="aa-items">
            {g.items.map((i) => (
              <li key={i.name}>
                <div>
                  <strong>{i.name}</strong>
                  {i.shared ? <span className="aa-shared">共有</span> : null}
                  <p>{i.does}</p>
                </div>
                <p className="aa-facts">
                  <span className={`aa-st is-${i.state}`}>{STATE_LABEL[i.state]}</span>
                  <span>{KIND_LABEL[i.kind]}</span>
                  <span>{i.when}</span>
                  <span>{i.tool}</span>
                  {i.jobs.length ? <span>{i.jobs.length}本</span> : null}
                  {i.failing ? <span className="aa-fail">うち{i.failing}本が失敗</span> : null}
                </p>
              </li>
            ))}
          </ul>
        </details>
      ))}
      <h3>決めていること</h3>
      <ul className="aa-notes">
        {data.rules.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      <p className="meta">本数の数え方: {s.excluded}。このうち{s.unlisted.jobs}本（失敗{s.unlisted.failing}本を含む）は、上の一覧に載せていない分野の物です。</p>
    </section>
  );
}

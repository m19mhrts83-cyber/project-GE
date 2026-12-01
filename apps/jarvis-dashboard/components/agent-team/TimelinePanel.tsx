"use client";

import type { CSSProperties } from "react";
import { useEffect, useState } from "react";
import {
  DAY_NAMES,
  formatMinutes,
  runsOn,
  type Timeline,
  type TimelineBlock,
  type TimelineEvent,
} from "@/lib/agentTeamSchedule";

/** 再生の速さ: 70ms ごとに 5 分進める（1日が約16秒） */
const TICK_MS = 70;
const STEP_MIN = 5;
/** 点を光らせておく時間（分） */
const GLOW_MIN = 45;
const ALL = "all";

function Face({ block, size = "" }: { block: TimelineBlock; size?: "" | "sm" | "lg" }) {
  const [broken, setBroken] = useState(false);
  const cls = `atl-face ${size} atl-${block.tone}`;
  if (block.icon && !broken) {
    // Slack の登録画像（外部 URL）。読めない時は頭文字の丸にする
    // eslint-disable-next-line @next/next/no-img-element
    return <img className={cls} src={block.icon} alt="" referrerPolicy="no-referrer" onError={() => setBroken(true)} />;
  }
  return (
    <span className={cls} aria-hidden>
      {block.mark}
    </span>
  );
}

type Lane = { key: string; label: string; block: TimelineBlock; face: boolean; items: TimelineEvent[] };

export default function TimelinePanel({ timeline, today }: { timeline: Timeline; today: number }) {
  const { blocks, events, always, regular, statuses, startMin, endMin } = timeline;
  const [sel, setSel] = useState(ALL);
  const [day, setDay] = useState(today);
  const [cur, setCur] = useState(startMin);
  const [playing, setPlaying] = useState(false);
  // 定例の表はスマホ幅だけ折りたたむ（広い画面では CSS で常に出す）
  const [regularOpen, setRegularOpen] = useState(false);

  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => setCur((c) => Math.min(endMin, c + STEP_MIN)), TICK_MS);
    return () => window.clearInterval(timer);
  }, [playing, endMin]);

  useEffect(() => {
    if (cur >= endMin) setPlaying(false);
  }, [cur, endMin]);

  const blockOf = new Map(blocks.map((b) => [b.key, b]));
  const selected = blockOf.get(sel);
  const shown = events.filter((e) => runsOn(e, day) && (sel === ALL || e.block === sel));
  const done = shown.filter((e) => e.min <= cur).reverse();
  const ratio = (min: number) => (min - startMin) / (endMin - startMin);
  const pct = (min: number) => `${(ratio(min) * 100).toFixed(2)}%`;

  let lanes: Lane[];
  if (!selected) {
    lanes = blocks.map((b) => ({
      key: b.key,
      label: b.name,
      block: b,
      face: true,
      items: shown.filter((e) => e.block === b.key),
    }));
  } else {
    // 曜日を替えても線路が増減しないように、社員は全曜日ぶんから拾う
    const names = Array.from(new Set(events.filter((e) => e.block === sel).map((e) => e.who)));
    lanes = names.length
      ? names.map((n) => ({ key: n, label: n, block: selected, face: false, items: shown.filter((e) => e.who === n) }))
      : [{ key: sel, label: selected.name, block: selected, face: true, items: [] }];
  }

  const watching = always.filter((a) => sel === ALL || a.block === sel);
  const hours: number[] = [];
  for (let h = Math.ceil((startMin + 1) / 180) * 3; h * 60 <= endMin; h += 3) hours.push(h);

  const rewind = () => {
    setPlaying(false);
    setCur(startMin);
  };
  const pickBlock = (key: string) => {
    setSel(key);
    rewind();
  };
  const toggle = () => {
    if (playing) return setPlaying(false);
    if (cur >= endMin) setCur(startMin);
    setPlaying(true);
  };

  return (
    <section className="card atl" id="timeline" aria-labelledby="atl-title">
      <h2 id="atl-title">いま、誰が・いつ・何を自動でしているか</h2>
      <p className="meta">
        顔を押すと、その隊だけに絞れます。「全体」では隊ごとに1本の線路、隊を選ぶと社員ごとの線路になります。▶
        で1日の時刻が進み、動く社員が点灯します。時刻は記録上の予定（{timeline.asOf}{" "}
        時点）で、毎回動いた保証ではありません。
      </p>

      <div className="atl-tabs" role="group" aria-label="隊を選ぶ">
        <button type="button" className="atl-tab" aria-pressed={sel === ALL} onClick={() => pickBlock(ALL)}>
          <span className="atl-face" aria-hidden>
            全
          </span>
          全体
        </button>
        {blocks.map((b) => (
          <button
            key={b.key}
            type="button"
            className={`atl-tab atl-${b.tone}`}
            aria-pressed={sel === b.key}
            onClick={() => pickBlock(b.key)}
          >
            <Face block={b} />
            {b.name}
          </button>
        ))}
      </div>

      <div className={`atl-intro ${selected ? `atl-${selected.tone}` : ""}`}>
        {selected ? (
          <Face key={selected.key} block={selected} size="lg" />
        ) : (
          <span className="atl-face lg" aria-hidden>
            全
          </span>
        )}
        <div>
          <strong>{selected ? selected.name : "全体"}</strong>
          <span className="meta">{selected ? selected.role : "隊ごとに1本の線路"}</span>
          <p>
            {selected
              ? selected.how
              : "線路の先頭の顔が、その隊を動かしている隊長です。顔を押すと、その隊の社員ごとの線路に切り替わります。"}
          </p>
        </div>
      </div>

      <div className="atl-ctl atl-days" role="group" aria-label="曜日">
        <span className="meta">曜日：</span>
        {DAY_NAMES.map((n, i) => (
          <button
            key={n}
            type="button"
            className="atl-btn"
            aria-pressed={day === i}
            onClick={() => {
              setDay(i);
              rewind();
            }}
          >
            {n}
          </button>
        ))}
      </div>
      <div className="atl-ctl">
        <button type="button" className="atl-btn atl-play" onClick={toggle}>
          {playing ? "❚❚ 一時停止" : "▶ 1日を再生"}
        </button>
        <button type="button" className="atl-btn" onClick={rewind}>
          最初から
        </button>
        <span className="meta">
          ● {statuses.run}（仕上げ中を含む）　○ {statuses.dev}　◌ {statuses.cand}
        </span>
      </div>

      <div className="atl-board">
        <div className="atl-track">
          <div className="atl-clock">
            <b>{formatMinutes(cur)}</b>
            <span className="meta">{DAY_NAMES[day]}曜日の流れ</span>
          </div>
          <div className="atl-lanes">
            {lanes.map((l) => (
              <div className="atl-lane" key={l.key}>
                <div className={`atl-lane-head ${l.face ? "has-face" : ""}`} title={l.label}>
                  {l.face ? <Face block={l.block} size="sm" /> : null}
                  <span>{l.label}</span>
                </div>
                <div className={`atl-rail atl-${l.block.tone}`}>
                  {l.items.map((e) => (
                    <button
                      key={e.id}
                      type="button"
                      className={`atl-stop is-${e.status} ${e.min <= cur && e.min > cur - GLOW_MIN ? "is-on" : ""}`}
                      style={{ left: pct(e.min) }}
                      title={`${e.time} ${e.who}`}
                      aria-label={`${e.time} ${e.who} ${e.what}`}
                      onClick={() => {
                        setPlaying(false);
                        setCur(e.min);
                      }}
                    />
                  ))}
                </div>
              </div>
            ))}
            <div className="atl-cursor" style={{ "--atl-r": ratio(cur) } as CSSProperties} aria-hidden />
          </div>
          <div className="atl-ticks" aria-hidden>
            <span />
            <div>
              {hours.map((h) => (
                <i key={h} style={{ left: pct(h * 60) }}>
                  {h}時
                </i>
              ))}
            </div>
          </div>
        </div>

        <div className="atl-now">
          <h3>{done.length ? "ここまでに動いた社員（新しい順）" : "この時刻に動いた社員"}</h3>
          {done.length ? (
            done.map((e) => {
              const b = blockOf.get(e.block)!;
              return (
                <div className={`atl-ev atl-${b.tone}`} key={e.id}>
                  <Face block={b} size="sm" />
                  <div>
                    <b className="atl-ev-time">{e.time}</b> <b>{e.who}</b>
                    <span className="atl-tag">{statuses[e.status]}</span>
                    {e.monthWeek ? <span className="atl-tag">第{e.monthWeek}週のみ</span> : null}
                    <p>{e.what}</p>
                  </div>
                </div>
              );
            })
          ) : (
            <p className="meta">
              {shown.length
                ? "▶ を押すと、ここに順に出てきます。"
                : "この曜日、この隊には時刻の決まった自動処理がありません。"}
            </p>
          )}
        </div>
      </div>

      {watching.length ? (
        <div className="atl-always">
          <h3>一日中、見張っている社員</h3>
          <ul>
            {watching.map((a) => (
              <li key={a.title}>
                <b>{a.title}</b>
                <span className="atl-tag">{statuses[a.status]}</span>
                <br />
                {a.what}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <h3 className="atl-h3">週・月で決まっている仕事</h3>
      <button
        type="button"
        className="atl-btn atl-fold"
        aria-expanded={regularOpen}
        aria-controls="atl-regular"
        onClick={() => setRegularOpen((v) => !v)}
      >
        {regularOpen ? "▲ 表を閉じる" : `▼ 表を開く（${regular.length}件）`}
      </button>
      <div id="atl-regular" className={`atl-regular ${regularOpen ? "is-open" : ""}`}>
        <p className="meta">毎日ではない定例です。上で曜日を選ぶと、その日の分も線路に出ます。</p>
        <table className="atl-table">
          <thead>
            <tr>
              <th>いつ</th>
              <th>誰</th>
              <th>何をする</th>
              <th>状態</th>
            </tr>
          </thead>
          <tbody>
            {regular.map((r) => (
              <tr key={`${r.when} ${r.who} ${r.what}`}>
                <td className="atl-when" data-l="いつ">
                  {r.when}
                </td>
                <td data-l="誰">{r.who}</td>
                <td data-l="何をする">{r.what}</td>
                <td data-l="状態">{statuses[r.status]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="meta atl-source">{timeline.sourceNote}</p>
    </section>
  );
}

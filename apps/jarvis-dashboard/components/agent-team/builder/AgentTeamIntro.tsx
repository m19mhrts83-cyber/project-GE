"use client";

import { useEffect, useState } from "react";
import { useReducedMotion } from "./useReducedMotion";

/**
 * 「AIエージェントチームとは」30秒（6段×5秒）。いけともさんの作り方を自分の言葉で要約（本文は写さない）。
 * 視差効果を減らす設定では6段を並べて静止表示。
 */
const STEPS = [
  { icon: "💬", title: "掘る", body: "会話で自分の仕事を掘り出す。何を・どのきっかけで・どこまで任せたいか。" },
  { icon: "🗂️", title: "編成図", body: "部門と AI 社員に分けて並べる。1体はアルバイト1人分の大きさ。" },
  { icon: "🔀", title: "流れ図", body: "1体ずつ、人・AI・プログラム・外部サービスの工程を番号つきで描く（ここでは flow.json）。" },
  { icon: "📋", title: "社員を作るプロンプト", body: "流れ図から、工程1つ＝1ステップの伴走プロンプトを出す（AI は呼ばずに差し込み）。" },
  { icon: "🛠️", title: "作る", body: "フォルダを開いた AI に貼り、簡単な所から1つずつ。お金・送信・削除は人が確かめる。" },
  { icon: "🌱", title: "育てる", body: "使って直す。チャットの直しは今回だけ、指示書（CLAUDE.md・flow.json）に書くと次回から。" },
];
const STEP_MS = 5000;

export default function AgentTeamIntro() {
  const reduced = useReducedMotion();
  const [i, setI] = useState(0);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    if (!playing || reduced) return;
    if (i >= STEPS.length - 1) {
      const t = window.setTimeout(() => setPlaying(false), STEP_MS);
      return () => window.clearTimeout(t);
    }
    const t = window.setTimeout(() => setI((x) => x + 1), STEP_MS);
    return () => window.clearTimeout(t);
  }, [playing, reduced, i]);

  const credit = (
    <p className="meta ab-intro-credit">
      出どころ: 池田朋弘さん（Workstyle Evolution）「自分専用AIエージェントチーム構築術」の作り方を自分の言葉で要約。本文は写していません。
    </p>
  );

  if (reduced) {
    return (
      <section className="ab-intro" aria-label="AIエージェントチームとは">
        <h2 className="ab-intro-h">AIエージェントチームとは（6段）</h2>
        <ol className="ab-intro-static">
          {STEPS.map((s) => (
            <li key={s.title}>
              <span aria-hidden>{s.icon}</span> <strong>{s.title}</strong> — {s.body}
            </li>
          ))}
        </ol>
        {credit}
      </section>
    );
  }

  const s = STEPS[i];
  return (
    <section className="ab-intro" aria-label="AIエージェントチームとは">
      <div className="ab-intro-top">
        <h2 className="ab-intro-h">AIエージェントチームとは（30秒）</h2>
        <div className="ab-intro-ctl">
          <button type="button" className="ab-btn" aria-label="前へ" onClick={() => setI((x) => Math.max(0, x - 1))} disabled={i === 0}>
            ◀
          </button>
          <button
            type="button"
            className="ab-btn ab-btn-primary"
            onClick={() => {
              if (!playing && i >= STEPS.length - 1) setI(0);
              setPlaying((p) => !p);
            }}
          >
            {playing ? "❚❚ 一時停止" : "▶ 再生"}
          </button>
          <button type="button" className="ab-btn" aria-label="次へ" onClick={() => setI((x) => Math.min(STEPS.length - 1, x + 1))} disabled={i >= STEPS.length - 1}>
            ▶
          </button>
        </div>
      </div>
      <ol className="ab-intro-steps" aria-label="6段">
        {STEPS.map((x, k) => (
          <li key={x.title}>
            <button
              type="button"
              className={`ab-intro-pill ${k === i ? "is-on" : ""} ${k < i ? "is-done" : ""}`}
              onClick={() => {
                setPlaying(false);
                setI(k);
              }}
              aria-current={k === i ? "step" : undefined}
            >
              <span aria-hidden>{x.icon}</span> {k + 1}. {x.title}
              {k === i && playing ? <span className="ab-intro-fill" key={`f${i}`} aria-hidden /> : null}
            </button>
          </li>
        ))}
      </ol>
      <div className="ab-intro-card" key={i} aria-live="polite">
        <span className="ab-intro-icon" aria-hidden>
          {s.icon}
        </span>
        <div>
          <strong>
            {i + 1}. {s.title}
          </strong>
          <p>{s.body}</p>
        </div>
      </div>
      {credit}
    </section>
  );
}

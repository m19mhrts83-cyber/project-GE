"use client";

import { useId, useState } from "react";
import type { PromptSummary, PromptSummaries } from "@/lib/agentFlow";
import CopyButton from "./CopyButton";
import { useBuilderWords } from "./words";

/** 「この依頼文で頼んでいること」。依頼文の全文と同じ表（Python）から作った短い要約。要約だけも写せる */
export function PromptSummaryBox({ summary, copyLabel = "概要をコピー" }: { summary: PromptSummary; copyLabel?: string }) {
  const text = [summary.title, ...summary.rows.map((r) => `${r.label}: ${r.items.join("・")}`)].join("\n");
  return (
    <div className="rl-sum">
      <p className="rl-sum-title">{summary.title}</p>
      <dl className="rl-sum-rows">
        {summary.rows.map((r) => (
          <div key={r.label}>
            <dt>{r.label}</dt>
            <dd>
              {r.items.length > 1 ? (
                <ul>
                  {r.items.map((x) => (
                    <li key={x}>{x}</li>
                  ))}
                </ul>
              ) : (
                r.items[0]
              )}
            </dd>
          </div>
        ))}
      </dl>
      <CopyButton text={text} label={copyLabel} className="ab-btn-ghost rl-sum-copy" />
    </div>
  );
}

/** 全文を見る（畳む）。開いた中でも写せる */
export function FullText({ text, label = "全文を見る" }: { text: string; label?: string }) {
  return (
    <details className="rl-full">
      <summary>
        {label}（{text.length.toLocaleString()} 字）
      </summary>
      <pre className="ab-prompt-text" tabIndex={0} aria-label="依頼文の全文">
        {text}
      </pre>
      <CopyButton text={text} label="全文をコピー" />
    </details>
  );
}

/**
 * 点検して直す往復（2026-12-06 松野さん）。
 * 手順 → ① 点検を頼む文（概要・本人の気づきを足す欄・全文・コピー）→ ② 直す依頼文（点検の結果を貼る欄・全文・コピー）。
 * 欄の中身はこの画面の中で依頼文に差し込むだけ。どこにも送らない・保存しない（ページを閉じると消える）。AI は呼ばない。
 */
export default function ReviewLoop({
  review,
  ownerBlock,
  fixRequest,
  summaries,
}: {
  review: string;
  ownerBlock: string;
  fixRequest: string;
  summaries: PromptSummaries;
}) {
  const words = useBuilderWords();
  const [notes, setNotes] = useState("");
  const [result, setResult] = useState("");
  const idA = useId();
  const idB = useId();
  const { slots, loop } = summaries;
  const n = notes.trim();
  const r = result.trim();
  // 気づきを書いた時だけ、点検の依頼文の末尾に足す
  const reviewText = n ? review + ownerBlock.replace(slots.owner_notes, n) : review;
  const fixText = fixRequest.replace(slots.review_result, r || slots.review_result).replace(slots.owner_notes, n || "なし");

  return (
    <div className="rl">
      <ol className="rl-steps" aria-label="点検して直す手順">
        {loop.steps.map((s, i) => (
          <li key={s}>
            <span className="rl-step-no" aria-hidden="true">
              {i + 1}
            </span>
            <span>{s}</span>
          </li>
        ))}
      </ol>
      <p className="rl-limit">{loop.limit}</p>

      <section className="rl-block" aria-labelledby={`${idA}-h`}>
        <h4 id={`${idA}-h`}>
          <span className="rl-tag">手順 1</span>点検を頼む文（{words.reviewer}に貼る）
        </h4>
        <PromptSummaryBox summary={summaries.review} />
        <label className="rl-label" htmlFor={idA}>
          私が思ったこと（気づき・直したい所）<small>書いた時だけ、依頼文の最後に「この点も点検して」と足します</small>
        </label>
        <textarea id={idA} className="rl-input" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="例: 工程 7 の後に、人が見る所が要ると思う" />
        <div className="rl-row">
          <CopyButton text={reviewText} label={n ? "点検を頼む文をコピー（気づき入り）" : "点検を頼む文をコピー"} className="ab-btn-primary" />
        </div>
        <FullText text={reviewText} />
      </section>

      <details className="rl-optional">
        <summary>
          手順 2 は、返ってきた指摘をそのまま{words.fixWho}に貼って「これ直して」で足ります。依頼文に組み立てたい時だけ、ここを開く（任意）
        </summary>
      <section className="rl-block" aria-labelledby={`${idB}-h`}>
        <h4 id={`${idB}-h`}>
          <span className="rl-tag">欄B・任意</span>直す依頼文を組み立てたい時だけ（{words.fixWho}に貼る）
        </h4>
        <PromptSummaryBox summary={summaries.fix} />
        <label className="rl-label" htmlFor={idB}>
          点検結果を貼る<small>上の「私が思ったこと」も一緒に入ります</small>
        </label>
        <textarea id={idB} className="rl-input" rows={5} value={result} onChange={(e) => setResult(e.target.value)} placeholder="返ってきた指摘を、そのまま貼る" />
        <div className="rl-row">
          <CopyButton text={fixText} label="直す依頼文をコピー" className="ab-btn-primary" />
          {!r ? <span className="rl-warn">点検結果がまだ空です（ひな形のままコピーされます）</span> : null}
        </div>
        <FullText text={fixText} />
      </section>
      </details>

      <p className="rl-note">
        欄に書いた中身は、この画面の中で依頼文に差し込むだけです。どこにも送らず、保存もしません（ページを閉じると消えます）。flow.json を直すのは、今までどおり会話と PR です。
      </p>
    </div>
  );
}

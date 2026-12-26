"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { judgeVoiceCorrections } from "@/app/actions/voiceCorrections";
import { useToast } from "@/components/Toast";
import { VOICE_BATCH_VERDICTS, VOICE_VERDICT, fillRest, picksSummary, type VoicePicks, type VoiceVerdict } from "@/lib/voiceCorrections";

type Row = { id: number; wrong: string; correct: string; meta: string; realWord: boolean };

/** 行ごとに答えを選び、最後に1回だけ確定する。最初は何も選ばない（AI の案を答えにしない） */
export default function VoiceReviewForm({ rows }: { rows: Row[] }) {
  const router = useRouter();
  const toast = useToast();
  const [picks, setPicks] = useState<VoicePicks>({});
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [pending, start] = useTransition();
  // 確定した行は一覧から消えるので、今ある行の答えだけを数える
  const live: VoicePicks = Object.fromEntries(rows.filter((r) => picks[r.id]).map((r) => [r.id, picks[r.id]]));
  const sum = picksSummary(live);

  function pick(id: number, v: VoiceVerdict) {
    setPicks((p) => ({ ...p, [id]: p[id] === v ? undefined : v }));
  }

  function submit() {
    const items = rows.flatMap((r) => (live[r.id] ? [{ id: r.id, verdict: live[r.id] as VoiceVerdict }] : []));
    if (!items.length) return;
    start(async () => {
      try {
        const r = await judgeVoiceCorrections(items, crypto.randomUUID());
        if (!r.ok) {
          toast.push(r.error, "err");
          return;
        }
        setErrors(Object.fromEntries(r.failed.map((f) => [f.id, f.error])));
        setPicks((p) => Object.fromEntries(Object.entries(p).filter(([id]) => !r.done.includes(Number(id)))));
        const bad = r.failed.length || r.notLogged;
        toast.push(
          `${r.done.length}件を確定しました${r.failed.length ? `。${r.failed.length}件はできませんでした` : ""}${r.notLogged ? `（判断ログは ${r.notLogged}件残せませんでした）` : ""}`,
          bad ? "err" : undefined,
        );
      } catch {
        toast.push("通信に失敗しました。画面を更新して残りを確かめてください", "err");
      }
      router.refresh();
    });
  }

  return (
    <div className="voice-review">
      <ul className="voice-review-key">
        <li>そう＝次から自動で置き換え</li>
        <li>印だけ＝普段も使う言葉。置き換えず候補の印を付ける</li>
        <li>違う＝使わない</li>
      </ul>
      <ul className="voice-review-list">
        {rows.map((r) => (
          <li key={r.id} className="card">
            <p className="voice-review-pair">
              「{r.wrong}」→「<strong>{r.correct}</strong>」
            </p>
            <p className="meta">{r.meta}</p>
            <div className="voice-review-choices" role="group" aria-label={`${r.wrong} の答え`}>
              {VOICE_BATCH_VERDICTS.filter((v) => !(r.realWord && v === "mark")).map((v) => (
                <button key={v} type="button" className={live[r.id] === v ? "btn primary" : "btn ghost"} aria-pressed={live[r.id] === v} disabled={pending} onClick={() => pick(r.id, v)}>
                  {VOICE_VERDICT[v].label}
                </button>
              ))}
            </div>
            {errors[r.id] ? <p className="voice-review-err">{errors[r.id]}</p> : null}
          </li>
        ))}
      </ul>
      <div className="voice-review-bar">
        <button type="button" className="btn ghost" disabled={pending || sum.n === rows.length} onClick={() => setPicks(fillRest(live, rows.map((r) => r.id), "yes"))}>
          残りを全部「そう」
        </button>
        <button type="button" className="btn primary" disabled={pending || !sum.n} onClick={submit}>
          {pending ? "確定しています…" : sum.text}
        </button>
      </div>
    </div>
  );
}

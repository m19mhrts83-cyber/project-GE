"use client";

import { useRouter } from "next/navigation";
import { useTransition } from "react";
import { judgeVoiceCorrection } from "@/app/actions/voiceCorrections";
import { useToast } from "@/components/Toast";
import { VOICE_VERDICT, type VoiceVerdict } from "@/lib/voiceCorrections";

function newKey(id: number): string {
  const r =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  return `voice:${id}:${r}`;
}

export default function VoiceCorrectionActions({ id }: { id: number }) {
  const router = useRouter();
  const toast = useToast();
  const [pending, start] = useTransition();

  function send(v: VoiceVerdict) {
    start(async () => {
      const r = await judgeVoiceCorrection(id, v, newKey(id));
      if (!r.ok) {
        toast.push(r.error, "err");
        return;
      }
      toast.push(r.logged ? VOICE_VERDICT[v].toast : `${VOICE_VERDICT[v].toast}（判断ログは残せませんでした）`, r.logged ? undefined : "err");
      router.refresh();
    });
  }

  return (
    <span style={{ display: "inline-flex", gap: 6, flexWrap: "wrap" }}>
      {(["yes", "mark", "no", "later"] as VoiceVerdict[]).map((v) => (
        <button key={v} className={v === "yes" ? "btn primary" : "btn ghost"} disabled={pending} onClick={() => send(v)}>
          {VOICE_VERDICT[v].label}
        </button>
      ))}
    </span>
  );
}

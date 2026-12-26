"use client";

import { useState } from "react";
import {
  DEAL_STAGES,
  DEAL_STAGE_LABEL,
  isDealStage,
  stageNeedsNote,
  type DealStage,
} from "@/lib/reDealStage";

/** 段階を選んで変える（松野さんが押す）。飛び級はメモ必須。記録のみ。 */
export default function DealStageSelect({
  dealId,
  stage,
  onChanged,
}: {
  dealId: string;
  stage: string | null | undefined;
  onChanged: () => void;
}) {
  const current = isDealStage(stage) ? stage : null;
  const [to, setTo] = useState<DealStage>(current ?? "candidate");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const needsNote = stageNeedsNote(current, to);

  async function submit() {
    setBusy(true);
    setMsg(null);
    try {
      const res = await fetch(`/api/re/deals/${encodeURIComponent(dealId)}/stage`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stage: to, note: note.trim() || undefined }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) {
        setMsg(j.error || "変更できませんでした");
      } else {
        setNote("");
        setMsg(j.changed ? "段階を変えました" : "すでにこの段階です");
        onChanged();
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ marginTop: 8, fontSize: 13 }}>
      <span className="meta">段階: {current ? DEAL_STAGE_LABEL[current] : "（未設定）"}　</span>
      <select
        value={to}
        onChange={(e) => setTo(e.target.value as DealStage)}
        style={{ fontSize: 13, padding: "2px 4px" }}
        aria-label="変える段階"
      >
        {DEAL_STAGES.map((s) => (
          <option key={s} value={s}>
            {DEAL_STAGE_LABEL[s]}
          </option>
        ))}
      </select>{" "}
      {needsNote ? (
        <input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="飛び級の理由（必須）"
          style={{ fontSize: 13, padding: "2px 6px", width: 180 }}
        />
      ) : null}{" "}
      <button
        type="button"
        disabled={busy || to === current || (needsNote && !note.trim())}
        onClick={() => void submit()}
        style={{ fontSize: 12, padding: "3px 8px" }}
      >
        段階を変える
      </button>
      {msg ? <span className="meta"> {msg}</span> : null}
    </div>
  );
}

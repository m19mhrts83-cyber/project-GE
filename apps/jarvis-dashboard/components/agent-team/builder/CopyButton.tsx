"use client";

import { useState } from "react";

/** 1タップでコピー。結果は読み上げにも伝える（aria-live） */
export default function CopyButton({
  text,
  label = "コピー",
  className = "",
}: {
  text: string;
  label?: string;
  className?: string;
}) {
  const [state, setState] = useState<"idle" | "ok" | "ng">("idle");
  return (
    <button
      type="button"
      className={`ab-btn ${className}`}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setState("ok");
        } catch {
          setState("ng");
        }
        window.setTimeout(() => setState("idle"), 2000);
      }}
    >
      {state === "ok" ? "コピーしました" : state === "ng" ? "コピーできません（長押しで選択）" : label}
      <span className="ab-sr" aria-live="polite">
        {state === "ok" ? `${label}：コピーしました` : ""}
      </span>
    </button>
  );
}

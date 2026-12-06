"use client";

import { useEffect, useRef, type ReactNode } from "react";

/**
 * 下の層（詳細・AI 向け）。ふだんは畳んでおき、図の「詳細を見る」や層の中への目次で開く。
 */
export default function AiLayer({ summary, children }: { summary: ReactNode; children: ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const openForHash = () => {
      const id = decodeURIComponent(window.location.hash.slice(1));
      if (!id || !ref.current) return;
      const target = document.getElementById(id);
      if (!target || !ref.current.contains(target)) return;
      ref.current.open = true;
      // 工程の行なら、その行も開く
      const row = target.querySelector(":scope > details") as HTMLDetailsElement | null;
      if (row) row.open = true;
      let p = target.parentElement;
      while (p && p !== ref.current) {
        if (p instanceof HTMLDetailsElement) p.open = true;
        p = p.parentElement;
      }
      requestAnimationFrame(() => target.scrollIntoView({ block: "start" }));
    };
    openForHash();
    window.addEventListener("hashchange", openForHash);
    return () => window.removeEventListener("hashchange", openForHash);
  }, []);
  return (
    <details className="ab-ai-layer" ref={ref} id="ai-layer">
      <summary>{summary}</summary>
      {children}
    </details>
  );
}

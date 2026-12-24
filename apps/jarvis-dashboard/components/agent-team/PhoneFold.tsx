"use client";

import { useEffect, useState, type ReactNode } from "react";

/**
 * スマホ幅（700px 以下）では閉じた見出し行にして、押して開く。PC 幅では今まで通り常に開いたまま（見出し行は出さない）。
 * `#<id>` で来た時・ページ内リンクで飛んできた時は開いてそこまで送る。
 */
export default function PhoneFold({
  id,
  title,
  hint,
  children,
}: {
  id: string;
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  const [narrow, setNarrow] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 700px)");
    const sync = () => setNarrow(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  useEffect(() => {
    const jump = () => {
      if (window.location.hash !== `#${id}`) return;
      setOpen(true);
      window.requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ block: "start" }));
    };
    jump();
    window.addEventListener("hashchange", jump);
    return () => window.removeEventListener("hashchange", jump);
  }, [id]);

  return (
    <details
      id={id}
      className="at-fold"
      open={!narrow || open}
      onToggle={(e) => {
        if (narrow) setOpen(e.currentTarget.open);
      }}
    >
      <summary className="at-fold-sum">
        <span className="at-fold-title">{title}</span>
        {hint ? <span className="at-fold-hint">{hint}</span> : null}
      </summary>
      <div className="at-fold-body">{children}</div>
    </details>
  );
}

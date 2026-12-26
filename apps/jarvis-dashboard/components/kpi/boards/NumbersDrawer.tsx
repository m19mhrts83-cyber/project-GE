"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

const FOCUSABLE = 'a[href], button:not(:disabled), [tabindex]:not([tabindex="-1"])';

/**
 * 「全部の数字」を右から引き出す板（直し v2 の 2段目）。ふだんは閉じておき、1枚目は行の列を主役にする。
 * 開く＝ボタン（Tab で届く。専用のキーは足さない）。閉じる＝Esc・閉じるボタン・外側を押す。
 * 閉じると、開いたボタンに選択が戻る。開いている間は Tab が板の中を回る。
 */
export default function NumbersDrawer({ label, summary, children }: { label: string; summary: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);

  const close = useCallback(() => {
    setOpen(false);
    // 開いたボタンに選択を戻す
    requestAnimationFrame(() => opener.current?.focus());
  }, []);

  useEffect(() => {
    if (!open) return;
    closeBtn.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === "Escape") {
        e.preventDefault();
        close();
        return;
      }
      if (e.key !== "Tab" || !panel.current) return;
      const els = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (!els.length) return;
      const first = els[0];
      const last = els[els.length - 1];
      const act = document.activeElement;
      if (!panel.current.contains(act)) {
        e.preventDefault();
        first.focus();
      } else if (e.shiftKey && act === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && act === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, close]);

  return (
    <>
      <button ref={opener} type="button" className="kb-drawer-open" data-kb-label={`${label}を開く`} aria-expanded={open} aria-controls="kb-drawer" onClick={() => setOpen(true)}>
        <span>{label}</span>
        <small>{summary}</small>
        <span aria-hidden="true">▸</span>
      </button>
      {open ? <div className="kb-drawer-back" onClick={close} aria-hidden="true" /> : null}
      <div
        ref={panel}
        id="kb-drawer"
        className={`kb-drawer${open ? " is-open" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        hidden={!open}
        {...(open ? { "data-kb-overlay": label } : {})}
      >
        <div className="kb-drawer-head">
          <h2>
            {label}
            <small>{summary}</small>
          </h2>
          <button ref={closeBtn} type="button" className="kb-btn kb-drawer-close" onClick={close}>
            閉じる
          </button>
        </div>
        {children}
      </div>
    </>
  );
}

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { undoPress, type BoardNotice } from "./RowButtons";

/** 知らせを出しておく時間（ミリ秒）。書き込みを待つ時間ではない（保存は押した時に済んでいる） */
export const TOAST_MS = 5000;

/** 読み直した後の行へ選択を戻す（行が出てくるまで少し待つ） */
function focusRow(rowId: string, tries = 20) {
  const el = Array.from(document.querySelectorAll<HTMLElement>("[data-kb-rowid]")).find((e) => e.dataset.kbRowid === rowId);
  const row = el?.matches("[data-kb-row]") ? el : el?.querySelector<HTMLElement>("[data-kb-row]");
  if (row && !el?.querySelector(".kb-btn.is-undo")) {
    row.focus();
    row.scrollIntoView({ block: "nearest" });
  } else if (tries > 0) window.setTimeout(() => focusRow(rowId, tries - 1), 150);
  else document.querySelector<HTMLElement>(".kb [data-kb-row]")?.focus();
}

/**
 * 画面下の知らせ（直し v2 の 3段目）。保存が受け付けられた後に「済みにしました・取り消す」を5秒出す。
 * 取り消す＝打ち消す行を足す。キーで押した時は「取り消す」に選択を移す（Enter で取り消し・↑↓ で行へ戻る・Esc で閉じる）。
 * 指で押した時も同じボタンをタップで取り消せる。選択やマウスが乗っている間は消さない。
 */
export default function BoardToast() {
  const router = useRouter();
  const [note, setNote] = useState<BoardNotice | null>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const undoBtn = useRef<HTMLButtonElement>(null);
  const hold = useRef(false);
  /** 消すまでの時間を数え始めた時刻（選択・マウスが乗っている間は進めない） */
  const shownAt = useRef(0);
  /** 知らせが出た時刻（出た直後の Enter を取り消しにしないため） */
  const bornAt = useRef(0);

  useEffect(() => {
    const on = (e: Event) => {
      const n = (e as CustomEvent<BoardNotice>).detail;
      shownAt.current = Date.now();
      bornAt.current = Date.now();
      setNote(n);
      if (n.kind === "undone" && n.focus) focusRow(n.rowId);
    };
    window.addEventListener("kb:notice", on);
    return () => window.removeEventListener("kb:notice", on);
  }, []);

  // キーで押した時は「取り消す」へ選択を移す（押した行は読み直しで動くので、選択が迷子にならないように）
  useEffect(() => {
    if (note?.kind === "saved" && note.focus && note.opId) undoBtn.current?.focus();
  }, [note]);

  const close = useCallback(() => setNote(null), []);

  // 5秒で消す。選択・マウスが乗っている間と、失敗の知らせは消さない
  useEffect(() => {
    if (!note || note.kind === "error") return;
    const t = window.setInterval(() => {
      if (hold.current || box.current?.contains(document.activeElement)) {
        shownAt.current = Date.now();
        return;
      }
      if (Date.now() - shownAt.current >= TOAST_MS) setNote(null);
    }, 250);
    return () => window.clearInterval(t);
  }, [note]);

  if (!note) return <div ref={box} className="kb-toast is-empty" role="status" aria-live="polite" />;
  const canUndo = note.kind === "saved" && !!note.opId;
  return (
    <div
      ref={box}
      className={`kb-toast is-${note.kind}`}
      role="status"
      aria-live="polite"
      onMouseEnter={() => (hold.current = true)}
      onMouseLeave={() => (hold.current = false)}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || e.nativeEvent.isComposing) return;
        e.preventDefault();
        e.stopPropagation();
        const back = note.kind === "saved" ? note.rowId : null;
        close();
        if (back) focusRow(back, 0);
      }}
    >
      <span className="kb-toast-text">{note.text}</span>
      {canUndo ? (
        <button
          ref={undoBtn}
          type="button"
          className="kb-btn kb-toast-undo"
          data-kb-label="取り消す"
          disabled={busy}
          onClick={(e) => {
            // 押した直後の Enter の押しっぱなしで、そのまま取り消してしまわないように少し待つ
            if (Date.now() - bornAt.current < 400 && e.detail === 0) return;
            const viaKey = e.detail === 0;
            setBusy(true);
            void undoPress(note.opId as string, note.rowId, viaKey, () => router.refresh()).finally(() => setBusy(false));
          }}
        >
          取り消す
        </button>
      ) : null}
      {note.kind === "saved" && !note.opId ? <small>（この押下は取り消せません）</small> : null}
      <button type="button" className="kb-btn kb-toast-close" data-kb-label="知らせを閉じる" onClick={close}>
        閉じる
      </button>
    </div>
  );
}

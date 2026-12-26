"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { guideItems, keyAllowed, moveBoard, moveIndex, navKey, type GuideCtx } from "@/lib/kpiBoardNav";

const ITEM = "[data-kb-item]";
const ROW = "[data-kb-row]";
const BTN = "[data-kb-btn]";

/**
 * KPI ボードのキー操作と、画面下の案内帯（直し v2 の 1段目）。
 * 選んでいる行に太い枠を1つだけ出す（data-kb-sel）。↑↓（J／K）＝行・←→＝枚・Enter＝行の主な操作（行はリンク）・
 * Tab＝行のボタンへ・Esc＝ボタンから行へ／1枚目へ。数字＝枚。
 * ボードにフォーカスがある時だけ効く（入力欄・日本語の変換中・⌘／Ctrl／Alt と一緒の時は効かない）。
 */
export default function BoardKeys({ boards, index }: { boards: { key: string; href: string }[]; index: number }) {
  const router = useRouter();
  const root = useRef<HTMLDivElement>(null);
  const [ctx, setCtx] = useState<GuideCtx>({ rows: 0, rowSelected: false, rowAction: null, rowButtons: [], onButton: null, boardIndex: index, boards: boards.length, overlay: null });

  const board = useCallback(() => root.current?.closest<HTMLElement>(".kb") ?? null, []);

  /** 今の DOM から案内帯の中身を作り直す */
  const sync = useCallback(() => {
    const kb = board();
    if (!kb) return;
    const sel = kb.querySelector<HTMLElement>("[data-kb-sel]");
    const act = document.activeElement as HTMLElement | null;
    const row = sel?.matches(ROW) ? sel : sel?.querySelector<HTMLElement>(ROW);
    const overlay = kb.querySelector<HTMLElement>("[data-kb-overlay]");
    setCtx({
      rows: Array.from(kb.querySelectorAll<HTMLElement>(ROW)).filter((r) => r.getClientRects().length > 0).length,
      rowSelected: !!sel,
      rowAction: row?.dataset.kbAct || null,
      rowButtons: sel ? Array.from(sel.querySelectorAll<HTMLButtonElement>(`${BTN}:not(:disabled)`)).map((b) => b.textContent?.trim() || "") : [],
      onButton: act?.matches(BTN) ? act.textContent?.trim() || null : null,
      boardIndex: index,
      boards: boards.length,
      overlay: overlay?.dataset.kbOverlay || null,
      other: act && kb.contains(act) && !act.closest(ITEM) && act.matches("a[href], button") ? act.dataset.kbLabel || "開く" : null,
    });
  }, [board, boards.length, index]);

  /** 行（か、その包み）を1つだけ選ぶ */
  const select = useCallback(
    (item: HTMLElement | null) => {
      const kb = board();
      if (!kb) return;
      kb.querySelectorAll("[data-kb-sel]").forEach((e) => e !== item && e.removeAttribute("data-kb-sel"));
      item?.setAttribute("data-kb-sel", "");
      sync();
    },
    [board, sync],
  );

  // 前からあるリンク（/kpi#kpi-… など）は長い画面の中の場所。ボードには # の行き先が無いので、全部の数字へ送る
  useEffect(() => {
    if (window.location.hash.length > 1) window.location.replace(`/kpi/all${window.location.search}${window.location.hash}`);
  }, []);

  useEffect(() => {
    const kb = board();
    if (!kb) return;
    const onFocus = (e: FocusEvent) => {
      const t = e.target as HTMLElement | null;
      const item = t?.closest<HTMLElement>(ITEM) ?? null;
      if (item) select(item);
      else sync();
    };
    kb.addEventListener("focusin", onFocus);
    // 一覧を読み直した時（ボタンを押した後など）も案内をそろえる
    const mo = new MutationObserver(() => sync());
    mo.observe(kb, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled", "data-kb-overlay"] });
    sync();
    return () => {
      kb.removeEventListener("focusin", onFocus);
      mo.disconnect();
    };
  }, [board, select, sync]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const kb = board();
      const t = e.target as HTMLElement | null;
      if (!kb || !t) return;
      if (!keyAllowed({ tag: t.tagName, editable: t.isContentEditable, inBoard: kb.contains(t), onBody: t === document.body, composing: e.isComposing, keyCode: e.keyCode, mods: e.metaKey || e.ctrlKey || e.altKey }))
        return;
      // 引き出しなどが開いている間は、その中の操作に任せる（閉じるのは開いた側が Esc で行う）
      if (kb.querySelector("[data-kb-overlay]")) return;
      const hit = boards.find((b) => b.key === e.key);
      if (hit) {
        e.preventDefault();
        router.push(hit.href);
        return;
      }
      const nav = navKey(e.key);
      if (!nav) return;
      // 出ていない行（iPhone 幅でたたんだ中身）は選ばない
      const rows = Array.from(kb.querySelectorAll<HTMLElement>(ROW)).filter((r) => r.getClientRects().length > 0);
      const onBtn = t.matches(BTN) ? t : null;
      const focusRow = (r: HTMLElement | undefined) => {
        if (!r) return;
        r.focus();
        r.scrollIntoView({ block: "nearest" });
      };
      if (nav === "up" || nav === "down") {
        if (!rows.length) return;
        e.preventDefault();
        const sel = kb.querySelector<HTMLElement>("[data-kb-sel]");
        const cur = sel ? rows.findIndex((r) => r === sel || sel.contains(r)) : -1;
        focusRow(rows[moveIndex(cur, rows.length, nav === "down" ? 1 : -1)]);
        return;
      }
      if (nav === "left" || nav === "right") {
        e.preventDefault();
        const dir = nav === "right" ? 1 : -1;
        if (onBtn) {
          const btns = Array.from(onBtn.closest(ITEM)?.querySelectorAll<HTMLButtonElement>(`${BTN}:not(:disabled)`) ?? []);
          btns[moveIndex(btns.indexOf(onBtn as HTMLButtonElement), btns.length, dir)]?.focus();
          return;
        }
        const next = moveBoard(index, boards.length, dir);
        if (next !== index) router.push(boards[next].href);
        return;
      }
      // Esc: ボタンにいれば行へ。行にいて1枚目でなければ1枚目へ
      if (onBtn) {
        e.preventDefault();
        focusRow(onBtn.closest(ITEM)?.querySelector<HTMLElement>(ROW) ?? undefined);
      } else if (index > 0 && kb.querySelector("[data-kb-sel]")) {
        e.preventDefault();
        router.push(boards[0].href);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [board, boards, index, router]);

  const items = guideItems(ctx);
  return (
    <div ref={root} className="kb-guide" role="note" aria-label="今使えるキー">
      {items.map((g) => (
        <span key={g.keys + g.label} className="kb-guide-item">
          <kbd>{g.keys}</kbd>
          {g.label}
        </span>
      ))}
    </div>
  );
}

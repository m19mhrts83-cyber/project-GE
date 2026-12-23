"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { pressBoardButton, undoBoardButton } from "@/app/actions/kpiBoard";
import { ACTION_LABEL, BOARD_ACTIONS, type BoardAction } from "@/lib/kpiBoardActions";

const HINT: Record<BoardAction, string> = {
  done: "済みにする（明日の朝も赤・黄なら行は戻る）",
  later: "明日の朝 7:00 まで隠す",
  handoff: "大佐へ渡す（大佐がアイテムにして担当へ振る）",
};

/** 保存が受け付けられた後に出す字 */
export const SAVED_TEXT: Record<BoardAction, string> = { done: "済みにしました", later: "あとでにしました（明日の朝 7:00 まで隠す）", handoff: "担当に渡しました（大佐が拾う）" };

export type BoardNotice =
  | { kind: "saved"; text: string; opId: string | null; rowId: string; focus: boolean }
  | { kind: "undone"; text: string; rowId: string; focus: boolean }
  | { kind: "error"; text: string };

/** 画面下の知らせ（BoardToast）へ伝える */
export function notify(n: BoardNotice) {
  window.dispatchEvent(new CustomEvent<BoardNotice>("kb:notice", { detail: n }));
}

/** 取り消す（打ち消す行を足す）。うまくいったら一覧を読み直す。結果は知らせに出す */
export async function undoPress(opId: string, rowId: string, focus: boolean, refresh: () => void) {
  let r: Awaited<ReturnType<typeof undoBoardButton>>;
  try {
    r = await undoBoardButton({ opId });
  } catch {
    r = { ok: false, error: "取り消せていません（通信）" };
  }
  if (!r.ok) {
    notify({ kind: "error", text: r.error });
    return false;
  }
  notify({ kind: "undone", text: r.logged ? "取り消しました" : "取り消しました（判断の記録だけ失敗。行の「取り消す」は効いています）", rowId, focus });
  refresh();
  return true;
}

/**
 * 行のボタン3つ。押すと操作 ID 付きで保存し、保存が受け付けられてから知らせ（済みにしました・取り消す）を出して一覧を読み直す。
 * 失敗した時は押したことにせず、「保存できていません」と出す。
 */
export default function RowButtons({ rowId, title, value, href }: { rowId: string; title: string; value: string | null; href: string | null }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [msg, setMsg] = useState<{ text: string; bad: boolean } | null>(null);
  const press = (action: BoardAction, viaKey: boolean) => {
    // 1押し＝1つの操作 ID。送り直しになっても同じ ID なので、表には1行しか入らない
    const opId = crypto.randomUUID();
    start(async () => {
      setMsg({ text: "保存中…", bad: false });
      let r: Awaited<ReturnType<typeof pressBoardButton>>;
      try {
        r = await pressBoardButton({ rowId, action, title, value, href, opId });
      } catch {
        r = { ok: false, error: "保存できていません（通信）。もう一度押してください" };
      }
      if (!r.ok) {
        setMsg({ text: r.error.startsWith("保存できていません") ? r.error : `保存できていません: ${r.error}`, bad: true });
        return;
      }
      setMsg(r.logged === false ? { text: "表には保存。判断の記録だけ失敗（もう一度押すと入る）", bad: true } : null);
      notify({ kind: "saved", text: SAVED_TEXT[action], opId: r.opId, rowId, focus: viaKey });
      router.refresh();
    });
  };
  return (
    <div className="kb-row-btns">
      {msg ? (
        <span className={`kb-row-msg${msg.bad ? " is-bad" : ""}`} role="status">
          {msg.text}
        </span>
      ) : null}
      {BOARD_ACTIONS.map((a) => (
        // 押した手段がキーか（detail が 0）で、知らせの「取り消す」へ選択を移すかを決める
        <button key={a} type="button" data-kb-btn="" className={`kb-btn is-${a}`} disabled={pending} title={HINT[a]} onClick={(e) => press(a, e.detail === 0)}>
          {ACTION_LABEL[a]}
        </button>
      ))}
    </div>
  );
}

/** 済みにした行・渡す手続き中の行に出す「取り消す」（知らせを見逃しても取り消せる） */
export function UndoButton({ opId, rowId }: { opId: string; rowId: string }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  return (
    <div className="kb-row-btns">
      <button type="button" data-kb-btn="" className="kb-btn is-undo" disabled={pending} title="押したボタンを取り消す（行は元に戻る）" onClick={(e) => { const viaKey = e.detail === 0; start(async () => { await undoPress(opId, rowId, viaKey, () => router.refresh()); }); }}>
        取り消す
      </button>
    </div>
  );
}

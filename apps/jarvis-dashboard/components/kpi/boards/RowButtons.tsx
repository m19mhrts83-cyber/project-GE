"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { pressBoardButton } from "@/app/actions/kpiBoard";
import { ACTION_LABEL, BOARD_ACTIONS, type BoardAction } from "@/lib/kpiBoardActions";

const HINT: Record<BoardAction, string> = {
  done: "済みにする（明日の朝も赤・黄なら行は戻る）",
  later: "明日の朝 7:00 まで隠す",
  handoff: "大佐へ渡す（大佐がアイテムにして担当へ振る）",
};

/** 行のボタン3つ。押すと記録し、一覧を読み直す。失敗した時は押したことにしない */
export default function RowButtons({ rowId, title, value, href }: { rowId: string; title: string; value: string | null; href: string | null }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [msg, setMsg] = useState<{ text: string; bad: boolean } | null>(null);
  const press = (action: BoardAction) =>
    start(async () => {
      setMsg(null);
      let r: Awaited<ReturnType<typeof pressBoardButton>>;
      try {
        r = await pressBoardButton({ rowId, action, title, value, href });
      } catch {
        r = { ok: false, error: "記録できませんでした（通信）" };
      }
      if (!r.ok) {
        setMsg({ text: r.error, bad: true });
        return;
      }
      if (r.logged === false) setMsg({ text: "表には記録。判断の記録だけ失敗（もう一度押すと入る）", bad: true });
      router.refresh();
    });
  return (
    <div className="kb-row-btns">
      {msg ? (
        <span className={`kb-row-msg${msg.bad ? " is-bad" : ""}`} role="status">
          {msg.text}
        </span>
      ) : null}
      {BOARD_ACTIONS.map((a) => (
        <button key={a} type="button" data-kb-btn="" className={`kb-btn is-${a}`} disabled={pending} title={HINT[a]} onClick={() => press(a)}>
          {ACTION_LABEL[a]}
        </button>
      ))}
    </div>
  );
}

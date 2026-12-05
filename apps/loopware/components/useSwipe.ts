"use client";

import { useRef, useState } from "react";
import { isHorizontalDrag, isSwipeBlocked, swipeDecision } from "@/lib/swipe";

/**
 * カードの左右スワイプ（指・ペンだけ。マウスでは文字選択を優先して動かさない）。
 * 返す dx でカードを動かし、決まったら onRight／onLeft を呼ぶ。決まらなければ 0 に戻る。
 */
export function useSwipe({ onRight, onLeft, enabled = true }: { onRight: () => void; onLeft: () => void; enabled?: boolean }) {
  const [dx, setDx] = useState(0);
  const start = useRef<{ x: number; y: number; id: number; live: boolean } | null>(null);

  const reset = () => {
    start.current = null;
    setDx(0);
  };

  const bind = {
    onPointerDown: (e: React.PointerEvent<HTMLElement>) => {
      if (!enabled || e.pointerType === "mouse" || isSwipeBlocked(e.target as HTMLElement)) return;
      start.current = { x: e.clientX, y: e.clientY, id: e.pointerId, live: false };
    },
    onPointerMove: (e: React.PointerEvent<HTMLElement>) => {
      const s = start.current;
      if (!s || s.id !== e.pointerId) return;
      const mx = e.clientX - s.x;
      const my = e.clientY - s.y;
      if (!s.live) {
        if (!isHorizontalDrag(mx, my)) {
          // 縦に動き出したらスクロールに任せる
          if (Math.abs(my) > 12) start.current = null;
          return;
        }
        s.live = true;
        try {
          e.currentTarget.setPointerCapture(e.pointerId);
        } catch {
          /* 取れなくても続ける */
        }
      }
      setDx(mx);
    },
    onPointerUp: (e: React.PointerEvent<HTMLElement>) => {
      const s = start.current;
      if (!s || s.id !== e.pointerId) return;
      const d = swipeDecision(e.clientX - s.x, e.clientY - s.y, window.innerWidth || 375);
      reset();
      if (d === "right") onRight();
      if (d === "left") onLeft();
    },
    onPointerCancel: reset,
  };

  return { dx, bind };
}

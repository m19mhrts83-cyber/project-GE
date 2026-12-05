"use client";

import { useEffect, useRef } from "react";
import { keyChoice } from "@/lib/keys";

/**
 * 1／2／3 などのキーで判断する。map は { "1": "take", ... }。enabled=false の間は何もしない。
 * 入力欄にフォーカス中・修飾キーつきは lib/keys.ts の keyChoice が除く。
 */
export function useDecisionKeys<T extends string>(map: Partial<Record<string, T>>, onChoice: (c: T) => void, enabled = true) {
  const ref = useRef(onChoice);
  ref.current = onChoice;
  const mapKey = JSON.stringify(map);
  useEffect(() => {
    if (!enabled) return;
    const m = JSON.parse(mapKey) as Partial<Record<string, T>>;
    const onKey = (e: KeyboardEvent) => {
      const c = keyChoice(e, m);
      if (!c) return;
      e.preventDefault();
      ref.current(c);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mapKey, enabled]);
}

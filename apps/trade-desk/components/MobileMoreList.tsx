"use client";

import { Children, useState, type CSSProperties, type ReactNode } from "react";
import { MOBILE_FIRST, mobileHidden } from "@/lib/mobileMore";

/**
 * スマホ幅だけ、最初の 20 件（と急ぎの件）を出して「あと N 件を表示」で足す。
 * 全件を描いて CSS で隠すので、PC の見た目と件数の集計は変わらない。
 */
export default function MobileMoreList({
  keep,
  style,
  children,
}: {
  /** 子と同じ順。true は何番目でも隠さない */
  keep: boolean[];
  style?: CSSProperties;
  children: ReactNode;
}) {
  const [shown, setShown] = useState(MOBILE_FIRST);
  const hidden = mobileHidden(keep, shown);
  const rest = hidden.filter(Boolean).length;
  return (
    <div style={style}>
      {Children.toArray(children).map((child, i) => (
        <div key={i} className={hidden[i] ? "m-more-hidden" : "m-more-item"}>
          {child}
        </div>
      ))}
      {rest > 0 ? (
        <button
          type="button"
          className="btn m-more-button"
          onClick={() => setShown((n) => n + MOBILE_FIRST)}
        >
          あと {rest} 件を表示
        </button>
      ) : null}
    </div>
  );
}

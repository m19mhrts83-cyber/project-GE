"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { NAV_TABS, navHidden, navState } from "@/lib/nav";
import { prefetchDesk } from "./deskPrefetch";

/** 上部に固定する4つのタブと、そのタブの中の画面（今いる画面を塗る）。lib/nav.ts が正本 */
export default function TopNav() {
  const path = usePathname() || "/";
  const sp = useSearchParams();
  const hidden = navHidden(path);
  const { tab, page, pages } = navState(path, sp?.toString() || "");

  // 手が空いたら判断デスク・残りのカードを先に読んでおく（開いた瞬間に出す）。今いる画面の分は読まない
  useEffect(() => {
    if (hidden) return;
    const run = () => {
      if (page?.key !== "desk") prefetchDesk("desk");
      if (page?.key !== "left") prefetchDesk("left");
    };
    const w = window as unknown as { requestIdleCallback?: (cb: () => void) => number; cancelIdleCallback?: (id: number) => void };
    if (typeof w.requestIdleCallback === "function") {
      const id = w.requestIdleCallback(run);
      return () => w.cancelIdleCallback?.(id);
    }
    const id = window.setTimeout(run, 800);
    return () => window.clearTimeout(id);
  }, [hidden, page?.key]);

  // 画面の行が横にはみ出す幅でも、今いる画面が見えるところまで送る
  const pagesRef = useRef<HTMLDivElement>(null);
  // 右にまだ札が続くときだけ「›」とフェードを出す
  const [more, setMore] = useState(false);
  useEffect(() => {
    const el = pagesRef.current;
    if (!el) { setMore(false); return; }
    const check = () => setMore(el.scrollWidth - el.scrollLeft - el.clientWidth > 4);
    check();
    el.addEventListener("scroll", check, { passive: true });
    window.addEventListener("resize", check);
    return () => { el.removeEventListener("scroll", check); window.removeEventListener("resize", check); };
  }, [pages.length, hidden, page?.key]);
  useEffect(() => {
    const el = pagesRef.current?.querySelector<HTMLElement>("a.on");
    el?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [page?.key]);

  // 指が触れた時点でデスク・残りのカードを読み始める（スマホでは手が空く時を待たない）
  const warm = (key: string) => {
    if (key === "desk") prefetchDesk("desk");
    if (key === "left") prefetchDesk("left");
  };

  if (hidden) return null;
  return (
    <nav className="topnav" aria-label="メイン">
      <div className="topnav-in">
        <div className="topnav-tabs" role="tablist">
          {NAV_TABS.map((t) => (
            <Link
              key={t.key}
              href={t.href}
              role="tab"
              aria-selected={t.key === tab}
              aria-current={t.key === tab ? "page" : undefined}
              className={t.key === tab ? "active" : ""}
              onPointerDown={() => warm(t.key)}
            >
              {t.label}
            </Link>
          ))}
        </div>
        {pages.length > 1 ? (
          <div className={`topnav-pages-wrap${more ? " more" : ""}`}>
          <div className="topnav-pages" aria-label="この中の画面" ref={pagesRef}>
            {pages.map((p) => (
              <Link
                key={p.key}
                href={p.href}
                className={page?.key === p.key ? "on" : ""}
                aria-current={page?.key === p.key ? "location" : undefined}
                onPointerDown={() => warm(p.key)}
              >
                {p.label}
              </Link>
            ))}
          </div>
          </div>
        ) : null}
      </div>
    </nav>
  );
}

"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { NAV_TABS, navHidden, navState } from "@/lib/nav";

/** 上部に固定する4つのタブと、そのタブの中の画面（今いる画面を塗る）。lib/nav.ts が正本 */
export default function TopNav() {
  const path = usePathname() || "/";
  const sp = useSearchParams();
  if (navHidden(path)) return null;
  const { tab, page, pages } = navState(path, sp?.toString() || "");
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
            >
              {t.label}
            </Link>
          ))}
        </div>
        {pages.length > 1 ? (
          <div className="topnav-pages" aria-label="この中の画面">
            {pages.map((p) => (
              <Link key={p.key} href={p.href} className={page?.key === p.key ? "on" : ""} aria-current={page?.key === p.key ? "location" : undefined}>
                {p.label}
              </Link>
            ))}
          </div>
        ) : null}
      </div>
    </nav>
  );
}

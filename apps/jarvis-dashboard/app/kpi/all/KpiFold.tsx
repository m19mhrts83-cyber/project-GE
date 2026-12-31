"use client";

import { useEffect, useState } from "react";

/**
 * /kpi/all のスマホ幅だけの開閉（表示の切り替えは globals.css の .kpi-all。PC はボタンごと出さず全部開いたまま）。
 * 一番近い [data-kpi-fold] に is-open を付け外しする。中身はサーバーで描いた物をそのまま使う。
 */
export function FoldButton({ label }: { label: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button
      type="button"
      className="kpi-tg"
      aria-expanded={open}
      onClick={(e) => {
        e.currentTarget.closest("[data-kpi-fold]")?.classList.toggle("is-open", !open);
        setOpen(!open);
      }}
    >
      <span className="kb-sr">{label}</span>
    </button>
  );
}

/** たたんだ中を指すアンカー（#kpi-…・#decision-volume など）は、開いてからそこへ送る */
export function HashOpener() {
  useEffect(() => {
    const phone = window.matchMedia("(max-width: 640px)");
    let timer: number | undefined;
    const go = () => {
      const id = decodeURIComponent(window.location.hash.slice(1));
      const el = phone.matches && id ? document.getElementById(id) : null;
      if (!el) return;
      for (let n: Element | null = el; n; n = n.parentElement) if (n instanceof HTMLDetailsElement) n.open = true;
      const box = el.closest("[data-kpi-fold]");
      if (box && !box.classList.contains("is-open")) box.querySelector<HTMLButtonElement>(".kpi-tg")?.click();
      window.clearTimeout(timer);
      timer = window.setTimeout(() => el.scrollIntoView({ block: "start" }), 0);
    };
    // 今の # と同じリンクをもう一度押した時は hashchange が来ないので、クリックでも見る
    const onClick = (e: MouseEvent) => {
      const a = e.target instanceof Element ? e.target.closest("a[href*='#']") : null;
      if (a && a.getAttribute("href")?.endsWith(window.location.hash)) window.setTimeout(go, 0);
    };
    go();
    window.addEventListener("hashchange", go);
    document.addEventListener("click", onClick);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("hashchange", go);
      document.removeEventListener("click", onClick);
    };
  }, []);
  return null;
}

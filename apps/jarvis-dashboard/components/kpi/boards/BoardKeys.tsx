"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

/**
 * KPI ボードのキー操作: 数字＝枚を切り替える・J／K＝行を上下・Enter＝開く（行はリンクなのでブラウザに任せる）。
 * 入力欄にいる時と、⌘／Ctrl／Alt と一緒の時は何もしない。
 */
export default function BoardKeys({ boards }: { boards: { key: string; href: string }[] }) {
  const router = useRouter();
  // 前からあるリンク（/kpi#kpi-… など）は長い画面の中の場所。ボードには # の行き先が無いので、全部の数字へ送る
  useEffect(() => {
    if (window.location.hash.length > 1) window.location.replace(`/kpi/all${window.location.search}${window.location.hash}`);
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
      const hit = boards.find((b) => b.key === e.key);
      if (hit) {
        e.preventDefault();
        router.push(hit.href);
        return;
      }
      const k = e.key.toLowerCase();
      if (k !== "j" && k !== "k") return;
      const rows = Array.from(document.querySelectorAll<HTMLElement>("[data-kb-row]"));
      if (!rows.length) return;
      e.preventDefault();
      const cur = rows.indexOf(document.activeElement as HTMLElement);
      const next = cur < 0 ? 0 : Math.min(rows.length - 1, Math.max(0, cur + (k === "j" ? 1 : -1)));
      rows[next].focus();
      rows[next].scrollIntoView({ block: "nearest" });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [boards, router]);
  return null;
}

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { keyAllowed, navKey } from "@/lib/kpiBoardNav";
import { KEYS_PER_PAGE, KEY_FILTERS, filterKeys, keyCounts, keyGuide, moveKey, pageCount, pageKeys, type KeyFilter, type KeyView } from "@/lib/kpiKeyBoard";

/**
 * キー盤（直し v2 の 4段目）: 1依頼＝1キー。探して開くだけ（書き込みはしない）。
 * 盤の中は矢印で選び、Enter で Mac の Orca を開く。絞り込み・ページ・枚の切り替えは Tab で届くボタン。
 * 「止まっている N件」などの数は全ページの数。押すとその印の依頼だけに絞る。
 * 指で使う画面（iPhone など）では開く先が無いので、番号と題と印を出すだけにする。
 */
export default function KeyBoard({ keys, boards }: { keys: KeyView[]; boards: { key: string; href: string }[] }) {
  const router = useRouter();
  const root = useRef<HTMLDivElement>(null);
  const [filter, setFilter] = useState<KeyFilter>("all");
  const [sel, setSel] = useState(-1);
  const [page, setPage] = useState(0);
  const [canOpen, setCanOpen] = useState(false);
  const [other, setOther] = useState<string | null>(null);
  /** キーで動かした時だけ、選んだキーへフォーカスを移す */
  const wantFocus = useRef(false);
  /** 同じキーへ戻る時（盤の外のボタンから ↓ など）も、フォーカスを移し直すための数 */
  const [tick, setTick] = useState(0);

  const counts = useMemo(() => keyCounts(keys), [keys]);
  const list = useMemo(() => filterKeys(keys, filter), [keys, filter]);
  const pages = pageCount(list.length);
  const cur = Math.min(page, pages - 1);
  const shown = pageKeys(list, cur);
  const start = cur * KEYS_PER_PAGE;
  /** Tab で盤に入った時に止まるキー（盤の中で Tab が止まるのは1つだけ） */
  const stop = sel >= start && sel < start + shown.length ? sel : start;

  useEffect(() => {
    const mq = window.matchMedia("(hover: hover) and (pointer: fine) and (min-width: 701px)");
    const on = () => setCanOpen(mq.matches);
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);

  useEffect(() => {
    if (!wantFocus.current) return;
    wantFocus.current = false;
    const el = root.current?.querySelector<HTMLElement>(`[data-kk-i="${stop}"]`);
    el?.focus();
    el?.scrollIntoView({ block: "nearest" });
  }, [stop, sel, cur, filter, tick]);

  const go = useCallback((i: number) => {
    if (i < 0) return;
    wantFocus.current = true;
    setSel(i);
    setPage(Math.floor(i / KEYS_PER_PAGE));
    setTick((n) => n + 1);
  }, []);

  const pick = useCallback((f: KeyFilter) => {
    setFilter(f);
    setSel(-1);
    setPage(0);
  }, []);

  const turn = useCallback((p: number) => {
    setSel(-1);
    setPage(p);
  }, []);

  // 盤の外の押せる物（絞り込み・ページ・枚のタブ）にいる時は、案内をその物の名前に替える
  useEffect(() => {
    const kb = root.current?.closest<HTMLElement>(".kb");
    if (!kb) return;
    const onFocus = () => {
      const a = document.activeElement as HTMLElement | null;
      setOther(a && kb.contains(a) && !a.closest("[data-kk-grid]") && a.matches("a[href], button") ? a.dataset.kbLabel || "開く" : null);
    };
    kb.addEventListener("focusin", onFocus);
    kb.addEventListener("focusout", onFocus);
    return () => {
      kb.removeEventListener("focusin", onFocus);
      kb.removeEventListener("focusout", onFocus);
    };
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const kb = root.current?.closest<HTMLElement>(".kb");
      const t = e.target as HTMLElement | null;
      if (!kb || !t) return;
      if (!keyAllowed({ tag: t.tagName, editable: t.isContentEditable, inBoard: kb.contains(t), onBody: t === document.body, composing: e.isComposing, keyCode: e.keyCode, mods: e.metaKey || e.ctrlKey || e.altKey }))
        return;
      const hit = boards.find((b) => b.key === e.key);
      if (hit) {
        e.preventDefault();
        router.push(hit.href);
        return;
      }
      const nav = navKey(e.key);
      if (!nav) return;
      const inGrid = !!t.closest("[data-kk-grid]");
      if (nav === "esc") {
        if (filter !== "all") {
          // 絞り込みをやめて、全部の先頭のキーへ戻る（フォーカスを見失わない）
          e.preventDefault();
          setFilter("all");
          go(0);
        } else if (inGrid) {
          e.preventDefault();
          router.push(boards[0].href);
        }
        return;
      }
      if (!list.length) return;
      // 盤の外のボタンにいる時: ↓ だけ盤へ戻る（左右はボタンの物なので取らない）
      if (!inGrid && t !== document.body) {
        if (nav !== "down") return;
        e.preventDefault();
        go(stop);
        return;
      }
      e.preventDefault();
      // 上下は、今の幅で実際に並んでいる列の数で動く
      const cells = Array.from(kb.querySelectorAll<HTMLElement>("[data-kk-i]"));
      const cols = cells.filter((c) => c.offsetTop === cells[0]?.offsetTop).length || 1;
      go(sel < 0 ? stop : moveKey(sel, list.length, nav, cols));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [boards, filter, go, list.length, router, sel, stop]);

  const selected = sel >= 0 && sel < list.length ? list[sel] : null;
  const guide = keyGuide({ keys: list.length, selected: !!selected, canOpen: canOpen && !!selected?.url, pages, other, filtered: filter !== "all" });

  return (
    <div ref={root} className="kk">
      <div className="kk-filters" role="group" aria-label="印で絞る（数は全ページの数）">
        {KEY_FILTERS.map((f) => (
          <button key={f.id} type="button" className={`kk-filter is-${f.id}${filter === f.id ? " is-on" : ""}`} aria-pressed={filter === f.id} onClick={() => pick(f.id)} data-kb-label={f.id === "all" ? "全部の依頼を出す" : `「${f.label}」だけに絞る`}>
            {f.label}
            <strong>{counts[f.id]}件</strong>
          </button>
        ))}
      </div>
      {list.length ? (
        <div className="kk-grid" data-kk-grid role="list" aria-label={`依頼のキー（${cur + 1}／${pages}ページ）`}>
          {shown.map((k, j) => {
            const i = start + j;
            const body = (
              <>
                <span className="kk-top">
                  <span className="kk-num">#{k.n}</span>
                  <span className="kk-word">{k.word}</span>
                </span>
                <span className="kk-title">{k.title}</span>
                <span className="kk-mark">
                  {k.label}
                  {k.bot ? <small>{k.bot}</small> : null}
                </span>
              </>
            );
            const common = {
              className: `kk-key is-${k.tone}${i === sel ? " is-sel" : ""}`,
              "data-kk-i": i,
              tabIndex: i === stop ? 0 : -1,
              onFocus: () => setSel(i),
              "aria-label": `依頼 ${k.n} ${k.title}。${k.word}・${k.label}`,
            };
            return (
              <div key={k.n} role="listitem" className="kk-cell">
                {canOpen && k.url ? (
                  <a {...common} href={k.url}>
                    {body}
                  </a>
                ) : (
                  <div {...common}>{body}</div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <p className="kb-empty">{filter === "all" ? "開いている依頼はありません" : "この印の依頼はありません"}</p>
      )}
      {pages > 1 ? (
        <div className="kk-pager" role="group" aria-label="ページ">
          <button type="button" className="kb-btn" disabled={cur === 0} onClick={() => turn(cur - 1)} data-kb-label="前のページを出す">
            前のページ
          </button>
          <span aria-live="polite">
            {cur + 1}／{pages}ページ（{list.length}件）
          </span>
          <button type="button" className="kb-btn" disabled={cur >= pages - 1} onClick={() => turn(cur + 1)} data-kb-label="次のページを出す">
            次のページ
          </button>
        </div>
      ) : null}
      <p className="kb-foot kk-touch-note">この画面では番号と題を見るだけです。依頼を開くのは Mac の Orca で行います。</p>
      <div className="kb-dock">
        <div className="kb-guide" role="note" aria-label="今使えるキー">
          {guide.map((g) => (
            <span key={g.keys + g.label} className="kb-guide-item">
              <kbd>{g.keys}</kbd>
              {g.label}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

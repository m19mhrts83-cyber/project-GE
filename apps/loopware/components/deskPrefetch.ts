"use client";

/**
 * 判断デスク・残りのカードを先に読み込んでおく（2026-12-05）。
 * 上部タブが表示されたら手の空いた時に1回だけ取りに行き、デスクを開いた瞬間にそれを使う。
 * - 使うのは1回だけ（使ったら捨てる）。古い一覧を出さないよう 60 秒で捨てる
 * - 判断したら捨てる（invalidateDesk）。item 指定の開き方では使わない
 */
type View = "desk" | "left";
type Entry = { at: number; p: Promise<Record<string, unknown>> };

const TTL_MS = 60_000;
const cache = new Map<View, Entry>();

const url = (v: View) => (v === "left" ? "/api/desk?surface=triage&view=left" : "/api/desk?surface=triage");

function load(v: View): Promise<Record<string, unknown>> {
  return fetch(url(v), { cache: "no-store" }).then((r) => r.json());
}

export function prefetchDesk(v: View) {
  const e = cache.get(v);
  if (e && Date.now() - e.at < TTL_MS) return;
  const p = load(v);
  p.catch(() => cache.delete(v));
  cache.set(v, { at: Date.now(), p });
}

/** 先に読んだものがあればそれを、無ければ今読む */
export function takeDesk(v: View): Promise<Record<string, unknown>> {
  const e = cache.get(v);
  cache.delete(v);
  if (e && Date.now() - e.at < TTL_MS) return e.p.catch(() => load(v));
  return load(v);
}

export function invalidateDesk() {
  cache.clear();
}

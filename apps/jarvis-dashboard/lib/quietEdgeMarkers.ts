/** Quiet Edge — グラフの「治療日マーカー」位置計算（日付は非公開の置き場から渡す） */

export type MarkerPos = {
  date: string;
  /** 描画 x（グラフ内座標） */
  x: number;
  /** ラベルの段（0=上段 / 1=下段。近い縦線どうしで重ならないよう交互） */
  row: 0 | 1;
};

const DAY_MS = 86_400_000;
const ts = (ymd: string) => Date.parse(`${ymd}T00:00:00Z`);

/** 日付 → データ点の（小数）添字。範囲外・不正は null */
export function indexForDate(dates: string[], ymd: string): number | null {
  const t = ts(ymd);
  if (!Number.isFinite(t) || dates.length === 0) return null;
  const first = ts(dates[0]);
  const last = ts(dates[dates.length - 1]);
  if (!(t >= first && t <= last)) return null;
  for (let i = 0; i < dates.length; i++) {
    const cur = ts(dates[i]);
    if (cur === t) return i;
    if (cur > t && i > 0) {
      const prev = ts(dates[i - 1]);
      return i - 1 + (t - prev) / Math.max(DAY_MS, cur - prev);
    }
  }
  return null;
}

/**
 * マーカー日付 → 縦線の x と ラベル段。
 * 日付リストが空・範囲外のみなら空配列（グラフは従来どおり）。
 * minGap(px) より近い縦線はラベル段を交互にして重なりを避ける。
 */
export function markerPositions(
  dates: string[],
  markers: string[] | null | undefined,
  xAt: (i: number) => number,
  minGap = 56,
): MarkerPos[] {
  const out: MarkerPos[] = [];
  const uniq = [...new Set(markers || [])].sort();
  for (const m of uniq) {
    const idx = indexForDate(dates, m);
    if (idx == null) continue;
    const x = xAt(idx);
    const prev = out[out.length - 1];
    const row: 0 | 1 = prev && x - prev.x < minGap ? (prev.row === 0 ? 1 : 0) : 0;
    out.push({ date: m, x, row });
  }
  return out;
}

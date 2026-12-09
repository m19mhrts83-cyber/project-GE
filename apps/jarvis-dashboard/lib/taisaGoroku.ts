/**
 * 大佐語録（/taisa-goroku）の部品。外部に依存しない（テストは tests/taisaGoroku.test.mjs）。
 * 表: supabase/migrations/20261209_taisa_quotes.sql ／ 集める: scripts/jarvis_taisa_goroku.py（土曜の朝）
 */

export type TaisaKind = "mojiri" | "kakugen";

export type TaisaQuote = {
  id: number;
  kind: TaisaKind;
  body: string;
  source_label: string | null;
  scene: string | null;
  said_on: string; // YYYY-MM-DD（JST）
};

export const KIND_LABEL: Record<TaisaKind, string> = {
  mojiri: "もじり",
  kakugen: "格言",
};

export function isKind(v: unknown): v is TaisaKind {
  return v === "mojiri" || v === "kakugen";
}

const WD = ["日", "月", "火", "水", "木", "金", "土"];

function parseYmd(ymd: string): Date {
  const [y, m, d] = ymd.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

function ymd(d: Date): string {
  return d.toISOString().slice(0, 10);
}

/** 週は土〜金（土曜の朝に前の週を集めるため）。その週の土曜日 */
export function weekStart(day: string): string {
  const d = parseYmd(day);
  const back = (d.getUTCDay() + 1) % 7; // 土=0, 日=1, … 金=6
  d.setUTCDate(d.getUTCDate() - back);
  return ymd(d);
}

export function mdw(day: string): string {
  const d = parseYmd(day);
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()}（${WD[d.getUTCDay()]}）`;
}

export function weekLabel(start: string): string {
  const end = parseYmd(start);
  end.setUTCDate(end.getUTCDate() + 6);
  return `${mdw(start)}〜${mdw(ymd(end))}の週`;
}

export type WeekGroup = { start: string; label: string; quotes: TaisaQuote[]; counts: Record<TaisaKind, number> };

/** 新しい順に並べ、週ごとにまとめる（週も新しい順） */
export function groupByWeek(quotes: TaisaQuote[], kind?: TaisaKind | null): WeekGroup[] {
  const shown = (kind ? quotes.filter((q) => q.kind === kind) : quotes.slice()).sort(
    (a, b) => b.said_on.localeCompare(a.said_on) || b.id - a.id,
  );
  const map = new Map<string, WeekGroup>();
  for (const q of shown) {
    const s = weekStart(q.said_on);
    let g = map.get(s);
    if (!g) {
      g = { start: s, label: weekLabel(s), quotes: [], counts: { mojiri: 0, kakugen: 0 } };
      map.set(s, g);
    }
    g.quotes.push(q);
    g.counts[q.kind] += 1;
  }
  return [...map.values()].sort((a, b) => b.start.localeCompare(a.start));
}

export function countKinds(quotes: TaisaQuote[]): Record<TaisaKind, number> {
  const c = { mojiri: 0, kakugen: 0 };
  for (const q of quotes) if (isKind(q.kind)) c[q.kind] += 1;
  return c;
}

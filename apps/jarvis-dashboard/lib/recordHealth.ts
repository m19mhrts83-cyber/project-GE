/** 記録の健康（integrity_checks・毎朝 7:10 の見張り）をカード用にまとめる。DB を読まない純関数。 */

export type IntegrityRow = {
  check_date: string;
  check_group?: string | null;
  check_name: string;
  status: "ok" | "miss" | "escalated" | "known" | string;
  detail?: string | null;
  metrics?: Record<string, unknown> | null;
  owner_bot?: string | null;
  auto_fixed?: boolean | null;
  fixed_at?: string | null;
};

export type RecordHealth = {
  checkDate: string | null;
  target: string | null;
  day: [string, number][];
  week: [string, number][];
  zero: string[];
  unrecorded: number | null;
  autoInserted: number | null;
  diary: { date: string; mac: string; drive: string }[];
  /** 30日の日記が Mac と Drive で同じ中身か・7日の届いた日。見張りが古い朝は null */
  diaryMatch: string | null;
  diaryWeek: string | null;
  problems: IntegrityRow[];
  /** 既知の欠け（本人が直さないと決めた物）。灰色で出し、欠けの数に入れない */
  known: IntegrityRow[];
  escalated: number;
};

function num(x: unknown): number | null {
  return typeof x === "number" && Number.isFinite(x) ? x : null;
}

function counts(x: unknown): [string, number][] {
  if (!x || typeof x !== "object") return [];
  return Object.entries(x as Record<string, unknown>)
    .filter(([, v]) => typeof v === "number")
    .map(([k, v]) => [k, v as number] as [string, number])
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

/** 最新の check_date の行だけでまとめる。 */
export function summarizeRecordHealth(rows: IntegrityRow[]): RecordHealth {
  const records = rows.filter((r) => (r.check_group || "records") === "records");
  const checkDate = records.reduce<string | null>((m, r) => (!m || r.check_date > m ? r.check_date : m), null);
  const latest = records.filter((r) => r.check_date === checkDate);
  const by = new Map(latest.map((r) => [r.check_name, r]));
  const summary = by.get("owner_decisions:summary");
  const sm = (summary?.metrics || {}) as Record<string, unknown>;
  const item = by.get("orca_item:unrecorded");
  const im = (item?.metrics || {}) as Record<string, unknown>;
  const diaryMap = new Map<string, { date: string; mac: string; drive: string }>();
  for (const r of latest) {
    const m = /^diary:(\d{4}-\d{2}-\d{2}):(mac|drive)$/.exec(r.check_name);
    if (!m) continue;
    const d = diaryMap.get(m[1]) || { date: m[1], mac: "-", drive: "-" };
    d[m[2] as "mac" | "drive"] = r.status;
    diaryMap.set(m[1], d);
  }
  const problems = latest
    .filter((r) => r.status === "miss" || r.status === "escalated")
    .sort((a, b) => (a.status === "escalated" ? 0 : 1) - (b.status === "escalated" ? 0 : 1) || a.check_name.localeCompare(b.check_name));
  return {
    checkDate,
    target: typeof sm.target === "string" ? sm.target : null,
    day: counts(sm.day),
    week: counts(sm.week),
    zero: Array.isArray(sm.zero) ? sm.zero.map(String) : [],
    unrecorded: num(im.unrecorded),
    autoInserted: num(im.auto_inserted),
    diary: [...diaryMap.values()].sort((a, b) => b.date.localeCompare(a.date)),
    diaryMatch: by.get("diary_match:30d")?.detail || null,
    diaryWeek: by.get("diary_week:7d")?.detail || null,
    problems,
    known: latest.filter((r) => r.status === "known").sort((a, b) => a.check_name.localeCompare(b.check_name)),
    escalated: problems.filter((r) => r.status === "escalated").length,
  };
}

export function statusLabel(s: string): string {
  return s === "ok" ? "OK" : s === "escalated" ? "2日続き" : s === "miss" ? "欠け" : s === "known" ? "既知" : s;
}

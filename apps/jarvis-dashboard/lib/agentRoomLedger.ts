/**
 * 室ごとの台帳（2026-12-06 松野さん決定）: 社員の仕様・設計の変更の履歴を、室ごとに並べる。
 * 元データ data/agentRoomLedger.json は scripts/agent_team_room_ledger.py が各社員の flow.json の review_log と
 * registry の段階の変化から週1で作る（手で書かない。AI 不使用）。画面（RoomLedgerPanel・OrgMotion）とテストで同じ関数を使う。
 */

export type LedgerRow = {
  member: string;
  member_name: string;
  kind: "review" | "stage";
  stage?: string;
  date: string;
  week_start?: string;
  change: string;
  decided_by: string;
  why: string;
  by: string;
  pr: string;
  missing: string[];
};

export type LedgerRoom = {
  id: string;
  name: string;
  has_folder: boolean;
  stopped: boolean;
  watcher: string;
  rows: LedgerRow[];
  counts: { rows: number; review: number; stage: number; missing: number };
  missing: { member: string; member_name: string; date: string; change?: string; lack: string[] }[];
  hidden: { member: string; member_name: string; date: string }[];
  unreadable: { member: string; member_name: string; path: string }[];
};

export type RoomLedger = {
  generated_by: string;
  source_note: string;
  row_rule: string;
  repo_url: string;
  rooms: LedgerRoom[];
  counts: { rows: number; review: number; stage: number; missing: number; hidden: number; unreadable: number };
};

/** 室の札に出す数（行数・欠け）。室が台帳に無ければ null（0 と言わない） */
export function ledgerCountsByRoom(ledger: RoomLedger | null | undefined): Record<string, { rows: number; missing: number; stopped: boolean }> {
  const out: Record<string, { rows: number; missing: number; stopped: boolean }> = {};
  for (const r of ledger?.rooms || []) out[r.id] = { rows: r.counts.rows, missing: r.counts.missing, stopped: r.stopped };
  return out;
}

/** 社員の室（番号の頭 + 00）。社員ページから室の台帳へ飛ぶのに使う */
export function roomOfMember(id: string): string {
  return /^\d{3}$/.test(id) ? `${id[0]}00` : "";
}

/** 社員ページの「見直しの履歴」と同じ社員の台帳の行（見直しの行だけ・新しい順） */
export function memberLedgerRows(ledger: RoomLedger | null | undefined, id: string): LedgerRow[] {
  const room = ledger?.rooms.find((r) => r.id === roomOfMember(id));
  return (room?.rows || []).filter((r) => r.member === id);
}

/** 表に出す日付。段階の変化は週の差なので「〜日付（週）」 */
export function ledgerDate(r: LedgerRow): string {
  return r.kind === "stage" ? `〜${r.date}（週）` : r.date;
}

export function prUrl(repo: string, pr: string): string {
  return repo && /^\d+$/.test(pr) ? `${repo}/pull/${pr}` : "";
}

/** 年代記（2026-12-06 松野さん）: 全室の台帳の行を、日付の古い順に月ごとに並べる。新しい記録は作らず、台帳の行を並べ替えるだけ（AI 不使用）。 */
export type ChronicleRow = LedgerRow & { room: string; room_name: string };
export type ChronicleMonth = { month: string; rows: ChronicleRow[]; ups: number };
export type ChronicleStats = { days: number; members: number; ups: number; reviews: number; first: string; last: string };

/** 段階が上がった出来事（registry の格上げ） */
export function isRankUp(r: LedgerRow): boolean {
  return r.kind === "stage" && r.stage === "up";
}

export function chronicleMonths(ledger: RoomLedger | null | undefined): ChronicleMonth[] {
  const all: ChronicleRow[] = [];
  for (const room of ledger?.rooms || []) for (const r of room.rows) all.push({ ...r, room: room.id, room_name: room.name });
  all.sort((a, b) => a.date.localeCompare(b.date) || a.room.localeCompare(b.room) || a.member.localeCompare(b.member));
  const months: ChronicleMonth[] = [];
  for (const r of all) {
    const m = r.date.slice(0, 7);
    let cur = months[months.length - 1];
    if (!cur || cur.month !== m) {
      cur = { month: m, rows: [], ups: 0 };
      months.push(cur);
    }
    cur.rows.push(r);
    if (isRankUp(r)) cur.ups += 1;
  }
  return months;
}

/** 小さな数字。台帳の行を数えるだけ。日数は最初の行から最後の行まで（今日の日付は使わない＝画面と生成物がずれない） */
export function chronicleStats(ledger: RoomLedger | null | undefined): ChronicleStats | null {
  const rows = (ledger?.rooms || []).flatMap((r) => r.rows);
  if (!rows.length) return null;
  const dates = rows.map((r) => r.date).sort();
  const first = dates[0];
  const last = dates[dates.length - 1];
  const days = Math.round((Date.parse(`${last}T00:00:00Z`) - Date.parse(`${first}T00:00:00Z`)) / 86400000) + 1;
  return {
    days,
    members: new Set(rows.map((r) => r.member)).size,
    ups: rows.filter(isRankUp).length,
    reviews: rows.filter((r) => r.kind === "review").length,
    first,
    last,
  };
}

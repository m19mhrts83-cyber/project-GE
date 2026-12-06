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

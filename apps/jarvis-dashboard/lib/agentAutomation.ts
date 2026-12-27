/**
 * /agent-team「チームの構成」「自動化の取り組み」— data/agentAutomation.json（手で直す）の型と集計。
 * 本数は jobs（定時の見張りの id）を数える。いまの色は /schedule-watch が正。
 */
export type AutomationItem = {
  name: string;
  does: string;
  /** auto=定期で自動 ask=頼んだ時 watch=見守り */
  kind: "auto" | "ask" | "watch";
  when: string;
  tool: string;
  state: "run" | "trial" | "unknown";
  /** 互助会に共有する一覧にも載せている物 */
  shared: boolean;
  /** snapshot の時点で失敗していた本数 */
  failing?: number;
  jobs: string[];
};
export type AutomationGenre = { id: string; title: string; summary: string; items: AutomationItem[] };
export type AgentAutomation = {
  as_of: string;
  share: { title: string; url: string; link_version: string; link_note: string; marks_version: string };
  team: {
    roles: { role: string; who: string; ai: string; does: string }[];
    council: { members: string[]; how: string; since: string };
    grok_note: string;
    unknown: string[];
  };
  snapshot: {
    at: string;
    total: number;
    by_place: Record<string, number>;
    by_state: { green: number; yellow: number; red: number; black: number; white: number };
    /** 下の一覧に載せていない分野の本数と、そのうち失敗していた本数 */
    unlisted: { jobs: number; failing: number };
    excluded: string;
  };
  rules: string[];
  genres: AutomationGenre[];
};

export const KIND_LABEL = { auto: "定期", ask: "頼む", watch: "見守り" } as const;
export const STATE_LABEL = { run: "稼働中", trial: "試行中", unknown: "未確認" } as const;

export const jobCount = (items: AutomationItem[]) => items.reduce((n, i) => n + i.jobs.length, 0);

/** 共有する物だけに絞る時は、該当のない分野ごと落とす */
export function visibleGenres(genres: AutomationGenre[], sharedOnly: boolean): AutomationGenre[] {
  if (!sharedOnly) return genres;
  return genres.map((g) => ({ ...g, items: g.items.filter((i) => i.shared) })).filter((g) => g.items.length > 0);
}

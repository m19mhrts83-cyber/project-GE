/**
 * 動く組織図（2026-12-06）: 骨組み（data/agentOrg.json）に、社員の段階・室の停止・ボットの休止を重ねる。
 * 骨組みは scripts/agent_team_org_chart.py が社員フォルダ・registry・Orca のボット一覧・相談役から作る（手で書かない）。
 * 段階などの「今の状態」は agentTeam.json（registry の投影）から。画面（OrgMotion）とテストで同じ関数を使う。
 */

export type OrgSkeleton = {
  generated_by: string;
  source_note: string;
  lead: { code: string; name: string; role: string } | null;
  advisors: { id: string; name: string; tool: string; role: string; tab: string }[];
  specialists: { code: string; name: string; area: string }[];
  rooms: {
    id: string;
    name: string;
    has_folder: boolean;
    captain: { code: string; name: string } | null;
    members: { id: string; name: string; registered: boolean }[];
  }[];
  mismatch: { folder_only: string[]; registry_only: string[] };
  counts: { rooms: number; members: number; captains: number; specialists: number; advisors: number };
  changes: { date: string; line: string }[];
};

/** 段階の色の鍵。run＝動いている／trial＝試運転中／build＝作っている途中／idea＝まだ案／stop＝止めている／unk＝登録がまだ */
export type OrgStage = "run" | "trial" | "build" | "idea" | "stop" | "unk";

export const ORG_STAGES: { key: OrgStage; status: string; word: string }[] = [
  { key: "run", status: "運用", word: "動いている" },
  { key: "trial", status: "運用確認", word: "試運転中" },
  { key: "build", status: "設計中", word: "作っている途中" },
  { key: "idea", status: "候補", word: "まだ案" },
  { key: "stop", status: "停止", word: "止めている" },
  { key: "unk", status: "", word: "登録がまだ" },
];

const STAGE_OF: Record<string, OrgStage> = { 運用: "run", 運用確認: "trial", 設計中: "build", 候補: "idea", 停止: "stop" };

export type OrgMemberView = { id: string; name: string; stage: OrgStage; status: string; word: string; flowNodes: number };
export type OrgRoomView = {
  id: string;
  name: string;
  stopped: boolean;
  movedTo: string;
  captain: { code: string; name: string; paused: boolean } | null;
  members: OrgMemberView[];
};
export type OrgView = {
  lead: { code: string; name: string; role: string; paused: boolean } | null;
  advisors: OrgSkeleton["advisors"];
  specialists: { code: string; name: string; area: string; paused: boolean }[];
  rooms: OrgRoomView[];
  stageCounts: Record<OrgStage, number>;
  lastChange: { date: string; line: string } | null;
};

type AgentLite = { id: string; status: string };
type DeptLite = { id: string; status?: string; moved_to?: string };
type BotLite = { code: string; paused?: boolean };

/** 骨組みに今の状態を重ねる。骨組みに居て登録に無い社員は「登録がまだ」（色を付けたふりをしない） */
export function buildOrgView(
  org: OrgSkeleton,
  agents: AgentLite[],
  departments: DeptLite[],
  bots: BotLite[] = [],
  flowNodes: Record<string, number> = {}
): OrgView {
  const statusOf = new Map(agents.map((a) => [a.id, a.status]));
  const deptOf = new Map(departments.map((d) => [d.id, d]));
  const paused = new Set(bots.filter((b) => b.paused).map((b) => b.code));
  const stageCounts: Record<OrgStage, number> = { run: 0, trial: 0, build: 0, idea: 0, stop: 0, unk: 0 };
  const rooms = org.rooms.map((r) => {
    const d = deptOf.get(r.id);
    return {
      id: r.id,
      name: r.name,
      stopped: (d?.status || "").startsWith("停止"),
      movedTo: d?.moved_to || "",
      captain: r.captain ? { ...r.captain, paused: paused.has(r.captain.code) } : null,
      members: r.members.map((m) => {
        const status = statusOf.get(m.id) || "";
        const stage = STAGE_OF[status] || "unk";
        stageCounts[stage] += 1;
        return { id: m.id, name: m.name, stage, status, word: ORG_STAGES.find((s) => s.key === stage)!.word, flowNodes: flowNodes[m.id] || 0 };
      }),
    };
  });
  return {
    lead: org.lead ? { ...org.lead, paused: paused.has(org.lead.code) } : null,
    advisors: org.advisors,
    specialists: org.specialists.map((s) => ({ ...s, paused: paused.has(s.code) })),
    rooms,
    stageCounts,
    lastChange: org.changes?.[0] ? { date: org.changes[0].date, line: org.changes[0].line } : null,
  };
}

/**
 * 社員の札が集まってくる前の、散らばった位置（px・角度）。番号から決まる（毎回同じ・乱数は使わない）。
 * 室ごとにまとまる動きの出発点。
 */
export function scatterOf(roomIndex: number, memberIndex: number): { dx: number; dy: number; rot: number } {
  const seed = roomIndex * 7 + memberIndex * 13 + 5;
  return { dx: ((seed * 53) % 221) - 110, dy: 36 + ((seed * 29) % 97), rot: ((seed * 17) % 25) - 12 };
}

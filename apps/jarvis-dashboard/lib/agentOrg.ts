/**
 * 動く組織図（2026-12-06）: 骨組み（data/agentOrg.json）に、社員の段階・室の停止・ボットの休止を重ねる。
 * 骨組みは scripts/agent_team_org_chart.py が社員フォルダ・registry・Orca のボット一覧・相談役から作る（手で書かない）。
 * 段階などの「今の状態」は agentTeam.json（registry の投影）から。画面（OrgMotion）とテストで同じ関数を使う。
 * 段階の名前・印・色の鍵は正の表（config/agent_stages.json・lib/agentStages.ts。6つ・2026-12-06）から。
 */
import { STAGES, baseStage } from "./agentStages.ts";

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

/** 段階の色の鍵。idea＝候補／build＝設計中／make＝製作中／trial＝運用確認／run＝運用／stop＝停止／unk＝登録がまだ */
export type OrgStage = "run" | "trial" | "make" | "build" | "idea" | "stop" | "unk";

/** 凡例の並び（動いている物を上に）。word は段階名（主）、plain は平易な言い方（小さく添える） */
export const ORG_STAGES: { key: OrgStage; status: string; word: string; plain: string; icon: string }[] = [
  ...(["運用", "運用確認", "製作中", "設計中", "候補", "停止"] as const).map((k) => {
    const s = STAGES.find((x) => x.key === k)!;
    return { key: s.tone as OrgStage, status: s.key, word: s.key, plain: s.plain, icon: s.icon };
  }),
  { key: "unk", status: "", word: "登録がまだ", plain: "", icon: "" },
];

function stageOfStatus(status: string): OrgStage {
  const k = baseStage(status);
  if (!k || !status) return "unk";
  return (STAGES.find((x) => x.key === k)?.tone as OrgStage) || "unk";
}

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
  const stageCounts: Record<OrgStage, number> = { run: 0, trial: 0, make: 0, build: 0, idea: 0, stop: 0, unk: 0 };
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
        const stage = stageOfStatus(status);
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

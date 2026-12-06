import data from "@/data/agentTeam.json";
import { findFlowRef, findFlowRefByFlowId, type FlowRef } from "@/lib/flowforgeAgentRef";

/** 社員の段階（6つ・2026-12-06 製作中を新設）。正の表は config/agent_stages.json */
export type AgentStatus = "候補" | "設計中" | "製作中" | "運用確認" | "運用" | "停止" | string;

export type PermissionMethod = {
  name: string;
  level: string;
  detail: string;
};

export type SiteLogin = {
  service: string;
  access?: string;
  note?: string;
};

export type AgentPermissions = {
  can_do: string;
  methods: PermissionMethod[];
  methods_filled: boolean;
  env_keys: string[];
  site_logins: SiteLogin[];
  site_logins_summary: string;
  has_site_logins: boolean;
  human_gate: string;
  secrets_note?: string;
  source?: string;
};

export type BotPermissions = {
  can_do: string;
  exec_level: string;
  secrets_policy: string;
  secrets_note?: string;
  site_logins: SiteLogin[];
  site_logins_summary: string;
  has_site_logins: boolean;
  human_gate: string;
  source?: string;
};

export type PermissionsMeta = {
  defaults?: {
    ai?: { human_gate?: string; secrets_note?: string };
    grok?: {
      secrets_policy?: string;
      secrets_note?: string;
      human_gate?: string;
    };
  };
  site_login_agent_ids?: string[];
  site_login_bot_ids?: string[];
  doc?: string;
  yaml?: string;
  note?: string;
};

export type TriggerKindId = "human" | "schedule" | "event" | "watch" | string;

export type TriggerKindMeta = {
  id: TriggerKindId;
  label: string;
  short?: string;
  meaning?: string;
};

export type TriggerKindState = {
  id: TriggerKindId;
  on: boolean;
  detail?: string;
  raw?: string;
  from_registry?: boolean;
};

export type ProcedureLink = {
  title: string;
  path?: string;
  url?: string;
  kind?: string;
};

export type ReportRow = {
  kind: string;
  destination: string;
  channels?: string[];
};

export type AgentOps = {
  trigger_kinds: TriggerKindState[];
  trigger_kinds_on: TriggerKindId[];
  trigger_kinds_label: string;
  triggers_filled?: boolean;
  when: string;
  registry_trigger?: string;
  registry_schedule?: string;
  primary_report: string;
  report_channels: string[];
  reports: ReportRow[];
  procedures: ProcedureLink[];
  procedure_count: number;
  source?: string;
};

export type OpsMeta = {
  updated?: string;
  trigger_kinds?: TriggerKindMeta[];
  slack_channels?: Record<string, { label?: string; meaning?: string }>;
  doc?: string;
  yaml?: string;
  note?: string;
};

export type AgentTeamAgent = {
  id: string;
  name: string;
  path: string;
  department_id: string;
  department_name: string;
  genre_id?: string;
  genre_name?: string;
  status: AgentStatus;
  /** registry に理由付きで書いた状態（例: 停止（318へ統合 2026-12-05））。status は5段階に寄せた値 */
  status_detail?: string;
  status_icon: string;
  report: string;
  trigger: string;
  schedule: string;
  tool_assigned: string;
  tool_fit: string;
  tool_notes: string;
  note: string;
  summary: string;
  flow_summary: string;
  builder_tag: string;
  mixup_kind: string;
  grok_counterpart: string;
  flowforge_id: string;
  flowforge_url: string;
  flowforge_share_url?: string;
  flowforge_edit_url?: string;
  /** 1社員に複数フローがある時の枝（例: 315-B）。agentId で個別に指定できる */
  extra_flows?: Array<{
    id: string;
    label?: string;
    flowforge_id: string;
    flowforge_url?: string;
    flowforge_share_url?: string;
  }>;
  permissions?: AgentPermissions;
  ops?: AgentOps;
};

export type AgentTeamDept = {
  id: string;
  name: string;
  path: string;
  genre_id?: string;
  genre_name?: string;
  /** BL（ブランチリーダー）＝室のリーダー役ボット。置いた室だけ入る */
  lead?: { name: string; kind?: string; status?: string; bot_name?: string; area?: string };
  /** 室の状態。registry の departments.<id>.status。停止の室だけ入る */
  status?: string;
  /** 停止した室の役目の移り先（例: "000"＝大佐） */
  moved_to?: string;
  status_detail?: string;
};

/** 停止した室か（registry の status: 停止 → sync で投影） */
export function isDeptStopped(d: Pick<AgentTeamDept, "status">): boolean {
  return (d.status || "").startsWith("停止");
}

/** Orca のボット（大佐・隊長・スペシャリスト）。config/orca_bots.json → sync で投影 */
export type OrcaBot = {
  code: string;
  name: string;
  nickname: string;
  area: string;
  kind: "team_lead" | "captain" | "specialist" | "other" | string;
  room: string;
  room_name: string;
  paused: boolean;
};

export type OrcaBotsPayload = {
  exported_at: string;
  source?: string;
  bots: OrcaBot[];
  rooms_without_lead?: string[];
  /** 停止した室（隊長待ちに数えない） */
  rooms_stopped?: string[];
};

/** 相談役（Orca の外のボット：番頭・ホーク・ジュゲム）。config/agent_team_advisors.yaml → sync */
export type AgentTeamAdvisor = {
  id: string;
  name: string;
  tool: string;
  role: string;
  /** 配下を見るタブ（例 grok） */
  tab?: string;
};

export type AgentTeamGenre = {
  id: string;
  name: string;
  order: number;
  summary: string;
  leaders: { grok: string; ai: string };
  ai_department_ids: string[];
  grok_department_ids: string[];
  nav_hints: string[];
  ai_agent_ids: string[];
  grok_bot_ids: string[];
  counts: {
    ai: number;
    grok: number;
    paired: number;
    ai_only: number;
    grok_only: number;
  };
};

export type GrokPillar = {
  id: string;
  name: string;
  role: string;
  note?: string;
};

export type GrokBot = {
  id: string;
  code: string;
  name: string;
  kind: string;
  work: string;
  schedule: string;
  drive_target: string;
  paste: string;
  department_id: string;
  department_name: string;
  channel: string;
  exec_level: string;
  genre_id?: string;
  genre_name?: string;
  permissions?: BotPermissions;
  ops?: AgentOps;
};

export type GrokDept = {
  id: string;
  name: string;
  channel: string;
  exec_level: string;
  bot_ids: string[];
  bot_count: number;
  genre_id?: string;
  genre_name?: string;
};

export type GrokMappingSide = "paired" | "ai_only" | "grok_only" | string;

export type GrokMapping = {
  side: GrokMappingSide;
  agent_id: string;
  agent_name: string;
  builder_tag: string;
  mixup_kind: string;
  grok_counterpart: string;
  grok_ids: string[];
  grok_labels: string[];
  grok_department?: string;
  role_split: string;
};

export type GrokPayload = {
  updated: string;
  index_doc?: string;
  mixup_doc?: string;
  pillars: GrokPillar[];
  departments: GrokDept[];
  bots: GrokBot[];
  mappings: GrokMapping[];
  mapping_counts?: {
    paired: number;
    ai_only: number;
    grok_only: number;
    all: number;
  };
  note?: string;
};

export type AgentTeamPayload = {
  updated: string;
  registry_updated: string;
  permissions_updated?: string;
  flowforge_base: string;
  flowforge_login_hint: string;
  flowforge_open_note: string;
  builder: { title: string; url: string; share_id: string };
  counts: Record<string, number>;
  genres?: AgentTeamGenre[];
  genre_note?: string;
  grok_orca?: GrokOrcaRelations;
  /** チーム Orca の全体リーダー（隊長たちの上） */
  team_lead?: { id: string; name: string; role?: string; does?: string };
  orca_bots?: OrcaBotsPayload | null;
  advisors?: AgentTeamAdvisor[];
  departments: AgentTeamDept[];
  agents: AgentTeamAgent[];
  grok?: GrokPayload;
  permissions_meta?: PermissionsMeta;
  ops_meta?: OpsMeta;
};

export type RelationKind = "compete" | "complement" | "one_side";

export type GrokOrcaDomain = {
  id: string;
  group: string;
  name: string;
  relation: RelationKind | string;
  confirm: boolean;
  grok: { codes: string[]; label: string };
  orca: {
    members: { id: string; name: string; status: string }[];
    leads: string[];
  };
  measures: string[];
  note: string;
};

export type GrokOrcaRelations = {
  updated: string;
  doc: string;
  relation_defs: Record<string, { label: string; meaning: string }>;
  measures: { id: string; label: string; how: string }[];
  horizontal: { id: string; side: string; name: string; role: string }[];
  horizontal_note: string;
  counts: Record<string, number>;
  domains: GrokOrcaDomain[];
};

export function getPermissionsMeta(): PermissionsMeta {
  return getAgentTeam().permissions_meta || {};
}

export function getOpsMeta(): OpsMeta {
  return getAgentTeam().ops_meta || {};
}

export function triggerKindLabel(
  id: string,
  meta?: TriggerKindMeta[]
): string {
  const hit = (meta || []).find((k) => k.id === id);
  return hit?.short || hit?.label || id;
}

export function reportChannelLabel(ch: string): string {
  const c = (ch || "").replace(/^#/, "");
  if (!c) return "—";
  return `#${c}`;
}

export function permissionLevelClass(level: string): string {
  const t = (level || "").trim();
  if (t === "○" || t === "✅" || t === "〇") return "at-perm-ok";
  if (t === "△") return "at-perm-mid";
  if (t === "×" || t === "✕" || t === "✗") return "at-perm-no";
  return "";
}

const STATUS_RANK: Record<string, number> = {
  運用確認: 0,
  製作中: 1,
  設計中: 2,
  運用: 3,
  候補: 4,
  停止: 5,
};

export function getAgentTeam(): AgentTeamPayload {
  return data as AgentTeamPayload;
}

export function getAgentById(id: string): AgentTeamAgent | undefined {
  return getAgentTeam().agents.find((a) => a.id === id);
}

/** agentId（315 / 315-B）→ フロー参照 */
export function getFlowRefById(id: string): FlowRef | undefined {
  return findFlowRef(getAgentTeam().agents, id);
}

export function getFlowRefByFlowId(flowId: string): FlowRef | undefined {
  return findFlowRefByFlowId(getAgentTeam().agents, flowId);
}

export function getGrok(): GrokPayload {
  return (
    getAgentTeam().grok || {
      updated: "",
      pillars: [],
      departments: [],
      bots: [],
      mappings: [],
    }
  );
}

export function getGrokOrca(): GrokOrcaRelations | undefined {
  return getAgentTeam().grok_orca;
}

export function getGenres(): AgentTeamGenre[] {
  const list = getAgentTeam().genres || [];
  return list.slice().sort((a, b) => (a.order ?? 99) - (b.order ?? 99));
}

export function getGrokBotById(id: string): GrokBot | undefined {
  return getGrok().bots.find((b) => b.id === id);
}

export function getMappingsForAgent(agentId: string): GrokMapping | undefined {
  return getGrok().mappings.find((m) => m.agent_id === agentId);
}

export function sortAgents(agents: AgentTeamAgent[]): AgentTeamAgent[] {
  return agents.slice().sort((a, b) => {
    const ra = STATUS_RANK[a.status] ?? 9;
    const rb = STATUS_RANK[b.status] ?? 9;
    if (ra !== rb) return ra - rb;
    return a.id.localeCompare(b.id, "ja");
  });
}

export function reportLabel(report: string): string {
  if (!report) return "—";
  if (report.startsWith("#")) return report;
  return `#${report}`;
}

export function statusClass(status: string): string {
  switch (status) {
    case "運用":
      return "at-st at-st-run";
    case "運用確認":
      return "at-st at-st-check";
    case "製作中":
      return "at-st at-st-make";
    case "設計中":
      return "at-st at-st-design";
    case "停止":
      return "at-st at-st-stop";
    default:
      return "at-st at-st-cand";
  }
}

export function mixupKindLabel(kind: string): string {
  switch (kind) {
    case "mac_twin":
      return "Mac側ツイン";
    case "lane":
      return "ミックスレーン";
    case "ai_only":
      return "AI社員のみ";
    case "grok_only":
      return "Grokのみ";
    case "none":
      return "対応なし";
    default:
      return kind || "—";
  }
}

/** 対応表・詳細で種別の読み方を補足する短文 */
export function mixupKindHint(kind: string): string {
  switch (kind) {
    case "mac_twin":
      return "実行の正＝対応Grok。このAI社員＝見守り・検収・補給・Slack（同じ仕事の二重実行はしない）";
    case "lane":
      return "特定Botの代替ではない。両系統の材料を並べて比較するレーン";
    case "ai_only":
      return "対応するGrok同型なし（Jarvis／Slack／Mac本線）";
    case "grok_only":
      return "対応するAI社員なし（Grok側のみ）";
    default:
      return "";
  }
}

export function mappingSideLabel(side: string): string {
  switch (side) {
    case "paired":
      return "対応あり";
    case "ai_only":
      return "AIのみ";
    case "grok_only":
      return "Grokのみ";
    default:
      return side || "—";
  }
}

/** 外部ブラウザ向け。共有があれば閲覧URL、なければ編集（AccountChooser） */
export function flowforgeOpenUrl(agent: AgentTeamAgent): string {
  return (
    agent.flowforge_share_url ||
    agent.flowforge_edit_url ||
    agent.flowforge_url ||
    ""
  );
}

export function flowforgeOpenLabel(agent: AgentTeamAgent): string {
  if (agent.flowforge_share_url) return "閲覧で開く";
  if (agent.flowforge_edit_url || agent.flowforge_url) return "編集で開く（作成アカウント）";
  return "—";
}


export { daysSince, STALE_DAYS } from "./agentTeamFreshness";

"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  flowforgeOpenLabel,
  flowforgeOpenUrl,
  isDeptStopped,
  mappingSideLabel,
  mixupKindLabel,
  permissionLevelClass,
  reportChannelLabel,
  reportLabel,
  sortAgents,
  statusClass,
  triggerKindLabel,
  type AgentTeamAgent,
  type AgentTeamDept,
  type AgentTeamGenre,
  type GrokOrcaRelations,
  type GrokPayload,
  type OpsMeta,
  type OrcaBotsPayload,
  type PermissionsMeta,
  STALE_DAYS,
} from "@/lib/agentTeam";
import { STAGES, STAGE_ORDER_DESC } from "@/lib/agentStages";
import type { AgentFlowSummary } from "@/lib/agentFlow";
import AgentTeamIntro from "@/components/agent-team/builder/AgentTeamIntro";
import OrgMotion from "@/components/agent-team/builder/OrgMotion";
import RoomLedgerPanel from "@/components/agent-team/RoomLedgerPanel";
import ChroniclePanel from "@/components/agent-team/ChroniclePanel";
import PhoneFold from "@/components/agent-team/PhoneFold";
import { ledgerCountsByRoom, type RoomLedger } from "@/lib/agentRoomLedger";
import type { OrgSkeleton } from "@/lib/agentOrg";

/** 動く組織図のこの家の呼び名（部品の既定は一般の言葉。デモは見本の言葉を渡す） */
const ORG_LABELS = {
  ownerName: "松野さん",
  leadRole: "チーム Orca の束ね",
  footNote: "社員フォルダとボットの一覧から、毎週土曜に自動で作り直します。",
  emptyLeadText: "大佐は未登録",
};

const ORCA_KIND_LABEL: Record<string, string> = {
  team_lead: "特命",
  captain: "隊長",
  specialist: "スペシャリスト",
};

/** 隊長・スペシャリスト（Orca のボット）。名前・番号・持ち場・担当する室 */
function OrcaBotsSection({
  orcaBots,
  departments,
}: {
  orcaBots?: OrcaBotsPayload | null;
  departments: AgentTeamDept[];
}) {
  const bots = orcaBots?.bots || [];
  if (!bots.length) return null;
  // 停止の室は隊長待ちに数えない（古い JSON でも室の status で外す）
  const pending = departments.filter(
    (d) => (orcaBots?.rooms_without_lead || []).includes(d.id) && !isDeptStopped(d)
  );
  const stopped = departments.filter(isDeptStopped);
  return (
    <section className="home-section at-orca-bots" aria-label="隊長・スペシャリスト">
      <div className="home-section-head">
        <h2 style={{ fontSize: "1.08rem", margin: 0 }}>
          隊長・スペシャリスト（Orca）
        </h2>
        <span className="meta">
          {bots.length}人
          {orcaBots?.exported_at ? ` · 一覧の書き出し: ${orcaBots.exported_at.slice(0, 10)}` : ""}
        </span>
      </div>
      <ul className="at-orca-list">
        {bots.map((b) => (
          <li key={b.code} className={`at-orca-card at-orca-${b.kind}`}>
            <span className="at-genre-leader-label">
              {b.code} · {ORCA_KIND_LABEL[b.kind] || b.kind}
              {b.paused ? "（休止中）" : ""}
            </span>
            <strong>{b.nickname || b.name}</strong>
            <span className="meta">持ち場: {b.area || "—"}</span>
            <span className="meta">
              {b.kind === "captain" && b.room
                ? `担当する室: ${b.room} ${b.room_name}`
                : b.kind === "team_lead"
                  ? "担当: 室をまたぐ件・隊長たちの上"
                  : "担当: 室をまたぐ専任"}
            </span>
          </li>
        ))}
      </ul>
      {pending.length ? (
        <p className="meta">
          隊長これから:{" "}
          {pending.map((d) => `${d.id} ${d.name}`).join(" · ")}
        </p>
      ) : null}
      {stopped.length ? (
        <p className="meta">
          停止:{" "}
          {stopped
            .map((d) => `${d.id} ${d.name}${d.moved_to ? `（役目は ${d.moved_to} へ）` : ""}`)
            .join(" · ")}
        </p>
      ) : null}
    </section>
  );
}

/** 最終更新日。STALE_DAYS 日以上あいたら注意の色 */
function FreshnessBadge({
  updated,
  checkedAt,
  days,
}: {
  updated: string;
  checkedAt?: string;
  /** 最終更新日と最終確認日の新しい方からの日数 */
  days: number | null;
}) {
  const stale = days !== null && days >= STALE_DAYS;
  return (
    <span
      className={`at-fresh ${stale ? "is-stale" : "is-ok"}`}
      title={
        stale
          ? `${STALE_DAYS}日以上、社員・隊長の変化が反映されていません。週の見直しで registry とボット一覧を確認してください`
          : "registry・ボット一覧から再生成した日（中身が変わった日）"
      }
    >
      最終更新日: {updated ? updated.slice(0, 10) : "—"}
      {checkedAt ? ` · 最終確認: ${checkedAt.slice(0, 10)}` : ""}
      {days !== null ? `（${days === 0 ? "今日" : `${days}日前`}）` : ""}
      {stale ? " ⚠ 古い可能性" : ""}
    </span>
  );
}

/** 詳細パンくず `/agent-team#genre-{id}` — Next.js はハッシュ着地が弱いので再試行してスクロール */
function genreHashDomId(): string | null {
  if (typeof window === "undefined") return null;
  const hash = decodeURIComponent(window.location.hash.replace(/^#/, "").trim());
  if (!hash.startsWith("genre-")) return null;
  return hash;
}

const STATUS_FILTERS = ["すべて", "運用確認", "製作中", "設計中", "運用", "候補", "停止"] as const;
type Tab = "genre" | "ai" | "status" | "org" | "grok" | "relation" | "map" | "perms" | "ops" | "maturity" | "activity";

/**
 * タブの構成（2026-12-06 構成の見直し）。上のタブは4つ、その中の見方を切り替える。
 * 名前・並び・最初に開く見方は、この表と DEFAULT_VIEW だけ直せば差し替えられる（中身の部品は触らない）。
 * 決まり: docs/AIエージェントチーム/社員ビルダー/AIエージェント画面_棚卸しと構成案_20261206.md
 */
type TabGroup = { id: string; label: string; pickLabel: string; views: { id: Tab; label: string }[] };
const TAB_GROUPS: TabGroup[] = [
  {
    id: "people",
    label: "社員",
    pickLabel: "並べ方",
    views: [
      { id: "ai", label: "室ごと" },
      { id: "genre", label: "分野ごと" },
      { id: "status", label: "状態ごと" },
      { id: "org", label: "編成の考え方" },
    ],
  },
  {
    id: "results",
    label: "動きと成績",
    pickLabel: "見る物",
    views: [
      { id: "activity", label: "今週の動き" },
      { id: "maturity", label: "成熟度" },
    ],
  },
  {
    id: "rules",
    label: "決まりごと",
    pickLabel: "見る物",
    views: [
      { id: "ops", label: "合図と報告先" },
      { id: "perms", label: "実行権限" },
    ],
  },
  {
    id: "grok",
    label: "Grok との関係",
    pickLabel: "見る物",
    views: [
      { id: "grok", label: "Grok Bot の一覧" },
      { id: "relation", label: "つながり" },
      { id: "map", label: "対応表" },
    ],
  },
];
/** 最初に開く見方（社員・室ごと） */
const DEFAULT_VIEW: Tab = "ai";
const groupOf = (view: Tab) => TAB_GROUPS.find((g) => g.views.some((v) => v.id === view)) || TAB_GROUPS[0];

/** 状態ごとの並び（動いている物を上に。止めた物は畳む）。段階名を主にし、平易な言い方は小さく添える（正の表 config/agent_stages.json） */
const STATUS_ORDER = STAGE_ORDER_DESC;
const STATUS_PLAIN: Record<string, string> = Object.fromEntries(STAGES.map((s) => [s.key, s.plain]));
type PermsSide = "ai" | "grok" | "site";
type OpsView = "triggers" | "procedures" | "reports";

/** AI社員の状態シグナル（色・印）— 正の表 docs/AIエージェントチーム/22_運用状態の識別（6段階・2026-12-06） */
const STATUS_LEGEND = (["運用確認", "製作中", "設計中", "運用", "候補", "停止"] as const).map((k) => {
  const s = STAGES.find((x) => x.key === k)!;
  return { status: s.key, icon: s.icon, meaning: s.next ? `${s.iketomo || s.plain}。次へ: ${s.next}` : s.iketomo || s.plain };
});

const REL_LABEL: Record<string, string> = {
  compete: "競う",
  complement: "補う",
  one_side: "片方だけ",
};

/** Grok と Orca の関係（領域ごと）。左＝Grok／右＝Orca。データは config/grok_orca_relations.yaml */
function RelationView({
  data,
  filter,
  onFilter,
}: {
  data: GrokOrcaRelations;
  filter: string;
  onFilter: (v: string) => void;
}) {
  const shown = data.domains.filter((d) => filter === "すべて" || d.relation === filter);
  const groups = Array.from(new Set(shown.map((d) => d.group)));
  const total = data.domains.length;
  return (
    <>
      <p className="at-hint">
        領域ごとに Grok（左）と Orca（右）を並べ、関係を3つに分けています。
        {(["compete", "complement", "one_side"] as const).map((k) => (
          <span key={k} className="at-rel-def">
            <span className={`at-rel at-rel-${k}`}>{data.relation_defs[k]?.label ?? REL_LABEL[k]}</span>
            {data.relation_defs[k]?.meaning}
          </span>
        ))}
        <span className="at-rel-def">
          <span className="at-rel-confirm">要確認</span>
          分類は文書からの読み取り。松野さんの了承待ち
        </span>
        {data.doc ? ` 詳細: ${data.doc}` : null}
      </p>

      <section className="at-rel-horizontal" aria-label="横のつながり">
        <h2 className="at-rel-h2">横のつながり</h2>
        <div className="at-rel-hgrid">
          {data.horizontal.map((h) => (
            <div key={h.id} className={`at-rel-hcard is-${h.side}`}>
              <strong>{h.name}</strong>
              <span>{h.role}</span>
            </div>
          ))}
        </div>
        {data.horizontal_note ? <p className="meta">{data.horizontal_note}</p> : null}
      </section>

      <div className="at-counts" aria-label="関係フィルタ">
        {(
          [
            ["すべて", "すべて", total],
            ["compete", "競う", data.counts.compete ?? 0],
            ["complement", "補う", data.counts.complement ?? 0],
            ["one_side", "片方だけ", data.counts.one_side ?? 0],
          ] as const
        ).map(([key, label, n]) => (
          <button
            key={key}
            type="button"
            className={`at-count ${filter === key ? "is-on" : ""}`}
            onClick={() => onFilter(key)}
          >
            <span>{label}</span>
            <strong>{n}</strong>
          </button>
        ))}
      </div>

      <p className="meta">
        比べる物差し：
        {data.measures.map((m) => m.label).join("・")}（数え方は関係表の docs を参照）
      </p>

      {groups.map((g) => (
        <section key={g} className="at-rel-group">
          <h2 className="at-rel-h2">{g}</h2>
          {shown
            .filter((d) => d.group === g)
            .map((d) => (
              <article key={d.id} className="at-rel-card">
                <header className="at-rel-head">
                  <h3>{d.name}</h3>
                  <span className={`at-rel at-rel-${d.relation}`}>
                    {data.relation_defs[d.relation]?.label ?? REL_LABEL[d.relation] ?? d.relation}
                  </span>
                  {d.confirm ? <span className="at-rel-confirm">要確認</span> : null}
                </header>
                <div className="at-rel-cols">
                  <div className="at-rel-col is-grok">
                    <span className="at-rel-side">Grok</span>
                    <p>{d.grok.label}</p>
                  </div>
                  <div className="at-rel-col is-orca">
                    <span className="at-rel-side">Orca</span>
                    {d.orca.leads.length ? <p className="at-rel-lead">{d.orca.leads.join(" ／ ")}</p> : null}
                    {d.orca.members.length ? (
                      <ul>
                        {d.orca.members.map((m) => (
                          <li key={m.id}>
                            {m.id} {m.name}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="at-rel-none">（対応する社員なし）</p>
                    )}
                  </div>
                </div>
                {d.note ? <p className="at-rel-note">{d.note}</p> : null}
                {d.measures.length ? (
                  <p className="at-rel-measure">物差し：{d.measures.join("・")}</p>
                ) : null}
              </article>
            ))}
        </section>
      ))}
    </>
  );
}

type Props = {
  departments: AgentTeamDept[];
  agents: AgentTeamAgent[];
  genres: AgentTeamGenre[];
  genreNote?: string;
  teamLead?: { id: string; name: string; role?: string; does?: string };
  orcaBots?: OrcaBotsPayload | null;
  counts: Record<string, number>;
  updated: string;
  /** 週次 GHA が registry と突き合わせた日時（agentTeamSyncState.json） */
  checkedAt?: string;
  /** サーバーで数えた「最終更新・最終確認の新しい方」からの日数（表示ずれを避けるため） */
  updatedDays?: number | null;
  flowforgeNote: string;
  builderUrl: string;
  builderTitle: string;
  grok: GrokPayload;
  grokOrca?: GrokOrcaRelations;
  permissionsMeta?: PermissionsMeta;
  permissionsUpdated?: string;
  opsMeta?: OpsMeta;
  /** 成熟度タブの中身（サーバーで描画した MaturityPanel） */
  maturity?: ReactNode;
  /** 週次稼働タブの中身（サーバーで描画した WeeklyActivityPanel） */
  activity?: ReactNode;
  activityCount?: number;
  /** 社員ビルダー: flow.json のある社員の要約（id → 工程数など） */
  flowSummaries?: Record<string, AgentFlowSummary>;
  /** 動く組織図の骨組み（data/agentOrg.json。scripts/agent_team_org_chart.py が作る） */
  org: OrgSkeleton;
  /** 室の台帳（scripts/agent_team_room_ledger.py が週1で作る） */
  ledger?: RoomLedger | null;
};

export default function AgentTeamClient({
  departments,
  agents,
  genres,
  genreNote,
  teamLead,
  orcaBots,
  counts,
  updated,
  checkedAt,
  updatedDays = null,
  flowforgeNote,
  builderUrl,
  builderTitle,
  grok,
  grokOrca,
  permissionsMeta,
  permissionsUpdated,
  opsMeta,
  maturity,
  activity,
  activityCount,
  flowSummaries = {},
  org,
  ledger = null,
}: Props) {
  const [tab, setTab] = useState<Tab>(DEFAULT_VIEW);
  const group = groupOf(tab);
  // タブごとに、最後に見ていた見方を覚えておく（タブを行き来しても戻れる）
  const [lastView, setLastView] = useState<Record<string, Tab>>({});
  useEffect(() => {
    setLastView((m) => (m[group.id] === tab ? m : { ...m, [group.id]: tab }));
  }, [group.id, tab]);
  const tabsRef = useRef<HTMLDivElement>(null);
  // ページ上の「社員を1体ずつ紹介する動きを見る」（#builder）: 組織紹介タブへ移り、ビルダーの枠まで送る
  const [builderJump, setBuilderJump] = useState(0);
  useEffect(() => {
    if (!builderJump || tab !== "org") return;
    const id = window.requestAnimationFrame(() =>
      document.getElementById("builder")?.scrollIntoView({ block: "start", behavior: "smooth" })
    );
    return () => window.cancelAnimationFrame(id);
  }, [builderJump, tab]);
  // ホームの「成熟度の詳細」から #maturity で来たら成熟度タブを開く
  useEffect(() => {
    // 週次レビュー（/review）・314 の Slack から #activity で来たら週次稼働タブを開く
    const open = () => {
      const hash = window.location.hash;
      if (hash === "#builder") {
        setTab("org");
        setBuilderJump((n) => n + 1);
        return;
      }
      // 見方の名前そのまま（#perms・#ops・#map など）でも開ける。社員ページの「…で一覧」から来る
      const named = (TAB_GROUPS.flatMap((g) => g.views.map((v) => v.id)) as string[]).includes(hash.slice(1)) ? (hash.slice(1) as Tab) : undefined;
      // ページ上部の飛び先（組織図・社員一覧・年代記）は「AIエージェント」の見方にある
      if (["#fold-org", "#fold-ledger", "#fold-list", "#fold-chronicle"].includes(hash)) {
        setTab("ai");
        return;
      }
      const target = hash.startsWith("#genre-") ? "genre" : named;
      if (!target) return;
      if (hash.startsWith("#genre-")) {
        setTab("genre");
        return; // 分野の札までの送りは下の genreHashDomId が受け持つ
      }
      setTab(target);
      // タブは上のパネル（時間の使い方・1日の流れ・今週の変化）より下にあるので、そこまで送る
      window.requestAnimationFrame(() => tabsRef.current?.scrollIntoView({ block: "start" }));
    };
    open();
    // 同じページの中のリンク（今週の変化 →「動きと成績」）でも開く
    window.addEventListener("hashchange", open);
    return () => window.removeEventListener("hashchange", open);
  }, []);
  const [genreFilter, setGenreFilter] = useState<string>("すべて");
  const [statusFilter, setStatusFilter] = useState<string>("すべて");
  const [deptFilter, setDeptFilter] = useState<string>("すべて");
  const [grokDeptFilter, setGrokDeptFilter] = useState<string>("すべて");
  const [mapFilter, setMapFilter] = useState<string>("すべて");
  const [relFilter, setRelFilter] = useState<string>("すべて");
  const [permsSide, setPermsSide] = useState<PermsSide>("ai");
  const [opsView, setOpsView] = useState<OpsView>("triggers");
  const [opsKindFilter, setOpsKindFilter] = useState<string>("すべて");
  const [opsReportFilter, setOpsReportFilter] = useState<string>("すべて");

  useEffect(() => {
    let cancelled = false;
    let retryTimer: number | undefined;
    let tries = 0;

    const apply = () => {
      if (cancelled) return;
      const domId = genreHashDomId();
      if (!domId) return;
      setTab("genre");
      const el = document.getElementById(domId);
      if (!el) {
        if (tries++ < 40) {
          retryTimer = window.setTimeout(apply, 50);
        }
        return;
      }
      tries = 0;
      window.requestAnimationFrame(() => {
        if (cancelled) return;
        el.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    };

    const restart = () => {
      tries = 0;
      if (retryTimer !== undefined) window.clearTimeout(retryTimer);
      apply();
    };

    restart();
    window.addEventListener("hashchange", restart);
    window.addEventListener("popstate", restart);
    return () => {
      cancelled = true;
      window.removeEventListener("hashchange", restart);
      window.removeEventListener("popstate", restart);
      if (retryTimer !== undefined) window.clearTimeout(retryTimer);
    };
  }, []);

  const agentsById = useMemo(() => {
    const m = new Map<string, AgentTeamAgent>();
    for (const a of agents) m.set(a.id, a);
    return m;
  }, [agents]);

  const botsById = useMemo(() => {
    const m = new Map<string, (typeof grok.bots)[0]>();
    for (const b of grok.bots) m.set(b.id, b);
    return m;
  }, [grok.bots]);

  const filtered = useMemo(() => {
    let list = agents;
    if (statusFilter !== "すべて") {
      list = list.filter((a) => a.status === statusFilter);
    }
    if (deptFilter !== "すべて") {
      list = list.filter((a) => a.department_id === deptFilter);
    }
    if (genreFilter !== "すべて" && tab === "ai") {
      list = list.filter((a) => a.genre_id === genreFilter);
    }
    return sortAgents(list);
  }, [agents, statusFilter, deptFilter, genreFilter, tab]);

  // 一覧は部門ごとの見出し行で折りたためる。スマホ幅では最初は全部閉じる
  const [collapsedDepts, setCollapsedDepts] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (window.matchMedia("(max-width: 700px)").matches) {
      setCollapsedDepts(new Set(departments.map((d) => d.id)));
    }
  }, [departments]);
  const toggleDept = (id: string) =>
    setCollapsedDepts((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const filteredByDept = useMemo(() => {
    const out: { dept: AgentTeamDept; rows: AgentTeamAgent[] }[] = [];
    for (const d of departments) {
      const rows = filtered.filter((a) => a.department_id === d.id);
      if (rows.length) out.push({ dept: d, rows });
    }
    const known = new Set(departments.map((d) => d.id));
    const rest = filtered.filter((a) => !known.has(a.department_id));
    if (rest.length) out.push({ dept: { id: "—", name: "部門未設定" } as AgentTeamDept, rows: rest });
    return out;
  }, [filtered, departments]);

  const byDept = useMemo(() => {
    const map = new Map<string, AgentTeamAgent[]>();
    for (const d of departments) map.set(d.id, []);
    for (const a of sortAgents(agents)) {
      const arr = map.get(a.department_id) || [];
      arr.push(a);
      map.set(a.department_id, arr);
    }
    return map;
  }, [agents, departments]);

  const grokBotsFiltered = useMemo(() => {
    let list = grok.bots;
    if (grokDeptFilter !== "すべて") {
      list = list.filter((b) => b.department_id === grokDeptFilter);
    }
    if (genreFilter !== "すべて" && tab === "grok") {
      list = list.filter((b) => b.genre_id === genreFilter);
    }
    return list;
  }, [grok.bots, grokDeptFilter, genreFilter, tab]);

  const grokByDept = useMemo(() => {
    const map = new Map<string, typeof grok.bots>();
    for (const d of grok.departments) map.set(d.id, []);
    for (const b of grok.bots) {
      const arr = map.get(b.department_id) || [];
      arr.push(b);
      map.set(b.department_id, arr);
    }
    return map;
  }, [grok.bots, grok.departments]);

  const mapCounts = grok.mapping_counts || {
    paired: 0,
    ai_only: 0,
    grok_only: 0,
    all: grok.mappings.length,
  };

  const mappingsFiltered = useMemo(() => {
    if (mapFilter === "すべて") return grok.mappings;
    if (mapFilter === "対応あり") {
      return grok.mappings.filter((m) => m.side === "paired");
    }
    if (mapFilter === "AIのみ") {
      return grok.mappings.filter((m) => m.side === "ai_only");
    }
    if (mapFilter === "Grokのみ") {
      return grok.mappings.filter((m) => m.side === "grok_only");
    }
    return grok.mappings;
  }, [grok.mappings, mapFilter]);

  const genresShown = useMemo(() => {
    if (genreFilter === "すべて") return genres;
    return genres.filter((g) => g.id === genreFilter);
  }, [genres, genreFilter]);

  const opsAgentsFiltered = useMemo(() => {
    let list = sortAgents(agents);
    if (opsKindFilter !== "すべて") {
      list = list.filter((a) =>
        (a.ops?.trigger_kinds_on || []).includes(opsKindFilter)
      );
    }
    if (opsReportFilter !== "すべて") {
      list = list.filter((a) =>
        (a.ops?.report_channels || []).includes(opsReportFilter) ||
        (a.ops?.primary_report || "").replace(/^#/, "") === opsReportFilter
      );
    }
    return list;
  }, [agents, opsKindFilter, opsReportFilter]);

  return (
    <>
      <div className="at-tabs at-tabs-4" role="tablist" aria-label="AIエージェントチームの見方" ref={tabsRef}>
        {TAB_GROUPS.map((g) => (
          <button
            key={g.id}
            type="button"
            role="tab"
            aria-selected={group.id === g.id}
            className={`at-tab ${group.id === g.id ? "is-on" : ""}`}
            onClick={() => setTab(lastView[g.id] || g.views[0].id)}
          >
            {g.label}
            {g.id === "people" ? <span className="at-tab-n">{agents.length}</span> : null}
          </button>
        ))}
      </div>
      <div className="at-views" role="group" aria-label={group.pickLabel}>
        <span className="at-views-label">{group.pickLabel}</span>
        <span className="at-views-seg">
          {group.views.map((v) => (
            <button
              key={v.id}
              type="button"
              aria-pressed={tab === v.id}
              className={`at-view ${tab === v.id ? "is-on" : ""}`}
              onClick={() => setTab(v.id)}
            >
              {v.label}
            </button>
          ))}
        </span>
      </div>

      {group.id === "people" && tab !== "status" ? (
        <p className="at-legend" aria-label="AI社員ステータスの凡例">
          <span className="at-legend-title">状態シグナル</span>
          {STATUS_LEGEND.map((row) => (
            <span key={row.status} className="at-legend-item" title={row.meaning}>
              <span className={statusClass(row.status)} aria-hidden>
                {row.icon}
              </span>
              <span className={statusClass(row.status)}>{row.status}</span>
              <span className="at-legend-mean">{row.meaning}</span>
            </span>
          ))}
        </p>
      ) : null}

      {tab === "status" ? (
        <div className="at-bystatus">
          {STATUS_ORDER.map((st) => {
            const list = agents.filter((a) => a.status === st);
            if (!list.length) return null;
            const meta = STATUS_LEGEND.find((x) => x.status === st);
            const rows = (
              <ul className="at-bystatus-list">
                {list.map((a) => (
                  <li key={a.id}>
                    <Link href={`/agent-team/${a.id}`}>
                      <span className="at-bystatus-id">{a.id}</span>
                      <span className="at-bystatus-name">{a.name}</span>
                      <span className="at-bystatus-room">{a.department_name}</span>
                      {flowSummaries[a.id] ? <span className="at-bystatus-flow">工程 {flowSummaries[a.id].nodes}</span> : null}
                    </Link>
                  </li>
                ))}
              </ul>
            );
            const head = (
              <>
                <span className={statusClass(st)} aria-hidden>
                  {meta?.icon}
                </span>
                <strong>{st}</strong>
                <span className="at-bystatus-raw">{STATUS_PLAIN[st] || ""}</span>
                <span className="at-bystatus-n">{list.length} 人</span>
              </>
            );
            return st === "停止" ? (
              <details key={st} className="card at-bystatus-card is-stopped">
                <summary>{head}</summary>
                {rows}
              </details>
            ) : (
              <section key={st} className="card at-bystatus-card">
                <h2>{head}</h2>
                {rows}
              </section>
            );
          })}
        </div>
      ) : null}

      {tab === "genre" ? (
        <>
          {genreNote ? <p className="at-hint">{genreNote}</p> : null}
          {teamLead || botsById.get("hawk") ? (
            <div className="at-genre-leaders at-team-leaders" aria-label="全体リーダー">
              <div>
                <span className="at-genre-leader-label">
                  AIエージェントチーム（Orca）全体リーダー
                </span>
                <strong>
                  {teamLead ? `${teamLead.id} 特命 ${teamLead.name}` : "—"}
                </strong>
                {teamLead?.role ? (
                  <span className="meta">{teamLead.role}</span>
                ) : null}
                {teamLead?.does ? (
                  <span className="meta">{teamLead.does}</span>
                ) : null}
              </div>
              <div>
                <span className="at-genre-leader-label">
                  Grok Bot 組織のリーダー
                </span>
                <strong>{botsById.get("hawk")?.name ?? "—"}</strong>
                {botsById.get("hawk")?.work ? (
                  <span className="meta">{botsById.get("hawk")?.work}</span>
                ) : null}
              </div>
            </div>
          ) : null}
          <OrcaBotsSection orcaBots={orcaBots} departments={departments} />
          <div className="at-filters" style={{ marginBottom: 14 }}>
            <label>
              ジャンル{" "}
              <select
                value={genreFilter}
                onChange={(e) => setGenreFilter(e.target.value)}
              >
                <option value="すべて">すべて</option>
                {genres.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.name}（AI {g.counts.ai} / Grok {g.counts.grok}）
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="at-genres">
            {genresShown.map((g) => {
              const aiList = sortAgents(
                g.ai_agent_ids
                  .map((id) => agentsById.get(id))
                  .filter(Boolean) as AgentTeamAgent[],
              );
              const grokList = g.grok_bot_ids
                .map((id) => botsById.get(id))
                .filter(Boolean) as typeof grok.bots;
              const aiRooms = departments.filter((d) =>
                g.ai_department_ids.includes(d.id),
              );
              const grokDepts = grok.departments.filter((d) =>
                g.grok_department_ids.includes(d.id),
              );
              return (
                <section key={g.id} className="at-genre-card" id={`genre-${g.id}`}>
                  <header className="at-genre-head">
                    <div>
                      <h2>{g.name}</h2>
                      <p className="meta">{g.summary}</p>
                    </div>
                    <div className="at-genre-stats" aria-label="件数">
                      <span>
                        AI <strong>{g.counts.ai}</strong>
                      </span>
                      <span>
                        Grok <strong>{g.counts.grok}</strong>
                      </span>
                      <span>
                        対応 <strong>{g.counts.paired}</strong>
                      </span>
                      <span className="meta">
                        AIのみ {g.counts.ai_only} · Grokのみ {g.counts.grok_only}
                      </span>
                    </div>
                  </header>

                  <div className="at-genre-leaders">
                    <div>
                      <span className="at-genre-leader-label">AI 側</span>
                      <strong>{g.leaders.ai || "—"}</strong>
                    </div>
                    <div>
                      <span className="at-genre-leader-label">Grok リーダー</span>
                      <strong>{g.leaders.grok || "—"}</strong>
                    </div>
                  </div>

                  {g.nav_hints?.length ? (
                    <p className="at-genre-nav meta">
                      ナビ目安: {g.nav_hints.join(" · ")}
                    </p>
                  ) : null}

                  <div className="at-genre-cols">
                    <div className="at-genre-col">
                      <h3>
                        AIエージェントチーム
                        <span className="at-org-n">{aiList.length}</span>
                      </h3>
                      {aiRooms.length ? (
                        <p className="meta at-genre-sub">
                          室:{" "}
                          {aiRooms
                            .map((d) => `${d.id} ${d.name}`)
                            .join(" · ")}
                        </p>
                      ) : null}
                      {aiRooms.map((d) => (
                        <p key={d.id} className="meta at-genre-sub">
                          {d.id} 隊長:{" "}
                          {isDeptStopped(d) ? (
                            <span
                              className={statusClass("停止")}
                              title={d.status_detail || "停止"}
                            >
                              ⛔ 停止
                              {d.moved_to ? `（役目は ${d.moved_to} へ）` : ""}
                            </span>
                          ) : d.lead?.name && d.lead.kind !== "pending" ? (
                            <>
                              {d.lead.name}
                              {d.lead.status ? `（${d.lead.status}）` : ""}
                            </>
                          ) : (
                            <span className="at-map-missing">隊長これから</span>
                          )}
                        </p>
                      ))}
                      <ul>
                        {aiList.map((a) => (
                          <li key={a.id}>
                            <Link href={`/agent-team/${a.id}`}>
                              <span
                                className={statusClass(a.status)}
                                title={a.status_detail || a.status}
                              >
                                {a.status_icon}
                              </span>
                              <span className="at-org-name">
                                {a.id} {a.name}
                              </span>
                            </Link>
                          </li>
                        ))}
                        {!aiList.length ? (
                          <li className="meta">AI社員なし</li>
                        ) : null}
                      </ul>
                    </div>
                    <div className="at-genre-col">
                      <h3>
                        Grok Bot
                        <span className="at-org-n">{grokList.length}</span>
                      </h3>
                      {grokDepts.length ? (
                        <p className="meta at-genre-sub">
                          部: {grokDepts.map((d) => d.name).join(" · ")}
                        </p>
                      ) : null}
                      <ul>
                        {grokList.map((b) => (
                          <li key={b.id}>
                            <span className="at-org-name">
                              {b.code && b.code !== "—" ? `${b.code} ` : ""}
                              {b.name}
                            </span>
                            <span className="meta at-org-work">{b.work}</span>
                          </li>
                        ))}
                        {!grokList.length ? (
                          <li className="meta">Grok Bot なし</li>
                        ) : null}
                      </ul>
                    </div>
                  </div>
                </section>
              );
            })}
          </div>
        </>
      ) : null}

      {tab === "ai" ? (
        <>
          <div className="at-counts" aria-label="状態別件数">
            {(
              [
                ["運用確認", "🟡", counts["運用確認"] ?? 0],
                ["製作中", "🟠", counts["製作中"] ?? 0],
                ["設計中", "🔵", counts["設計中"] ?? 0],
                ["運用", "🟢", counts["運用"] ?? 0],
                ["候補", "⚪", counts["候補"] ?? 0],
                ["停止", "⛔", counts["停止"] ?? 0],
              ] as const
            ).map(([label, icon, n]) => (
              <button
                key={label}
                type="button"
                className={`at-count ${statusFilter === label ? "is-on" : ""}`}
                title={
                  STATUS_LEGEND.find((r) => r.status === label)?.meaning || label
                }
                onClick={() =>
                  setStatusFilter(statusFilter === label ? "すべて" : label)
                }
              >
                <span className={statusClass(label)} aria-hidden>
                  {icon}
                </span>
                <span className={statusClass(label)}>{label}</span>
                <strong>{n}</strong>
              </button>
            ))}
          </div>

          <AgentTeamIntro />

          <p className="at-hint">{flowforgeNote}</p>

          <PhoneFold id="fold-org" title={`組織図（${departments.length}室）`} hint="室ごとの社員の並び">
            <section className="home-section">
              <div className="home-section-head">
                <h2 style={{ fontSize: "1.08rem", margin: 0 }}>組織図（{departments.length}室）</h2>
              </div>
              <OrgMotion org={org} agents={agents} departments={departments} orcaBots={orcaBots} flowSummaries={flowSummaries} onAdvisorTab={(t) => setTab(t as Tab)} ledgerCounts={ledgerCountsByRoom(ledger)} {...ORG_LABELS} />
            </section>
          </PhoneFold>

          {ledger ? (
            <PhoneFold id="fold-ledger" title="室の台帳" hint="設計の変更の履歴">
              <RoomLedgerPanel ledger={ledger} />
            </PhoneFold>
          ) : null}

          <PhoneFold id="fold-list" title="社員一覧" hint="部門ごとに開いて見る">
          <section className="home-section">
            <div className="home-section-head">
              <h2 style={{ fontSize: "1.08rem", margin: 0 }}>一覧</h2>
              <span className="meta">{filtered.length}件</span>
            </div>
            <div className="at-filters">
              <label>
                ジャンル{" "}
                <select
                  value={genreFilter}
                  onChange={(e) => setGenreFilter(e.target.value)}
                >
                  <option value="すべて">すべて</option>
                  {genres.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                状態{" "}
                <select
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                >
                  {STATUS_FILTERS.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                部門{" "}
                <select
                  value={deptFilter}
                  onChange={(e) => setDeptFilter(e.target.value)}
                >
                  <option value="すべて">すべて</option>
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.id} {d.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="at-table-wrap">
              <table className="at-table">
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>名前</th>
                    <th>ジャンル</th>
                    <th>部門</th>
                    <th>状態</th>
                    <th>合図</th>
                    <th>報告</th>
                    <th>ツール</th>
                    <th>Grok</th>
                    <th>工程</th>
                    <th>フロー</th>
                  </tr>
                </thead>
                {filteredByDept.map(({ dept, rows }) => {
                  const folded = collapsedDepts.has(dept.id);
                  return (
                    <tbody key={dept.id}>
                      <tr className="at-dept-row">
                        <th colSpan={11} scope="colgroup">
                          <button type="button" className="at-dept-btn" aria-expanded={!folded} onClick={() => toggleDept(dept.id)}>
                            <span aria-hidden>{folded ? "▸" : "▾"}</span>
                            {dept.id} {dept.name}
                            <small>{rows.length}人</small>
                          </button>
                        </th>
                      </tr>
                      {folded ? null : (
                        <>
                  {rows.map((a) => (
                    <tr key={a.id}>
                      <td>
                        <Link href={`/agent-team/${a.id}`}>{a.id}</Link>
                      </td>
                      <td>
                        <Link href={`/agent-team/${a.id}`}>
                          {a.id} {a.name}
                          {a.builder_tag ? (
                            <span className="at-tag">{a.builder_tag}</span>
                          ) : null}
                        </Link>
                      </td>
                      <td className="meta">{a.genre_name || "—"}</td>
                      <td className="meta">
                        {a.department_id} {a.department_name}
                      </td>
                      <td>
                        <span className={statusClass(a.status)}>
                          {a.status_icon} {a.status}
                        </span>
                      </td>
                      <td className="meta">{a.schedule || a.trigger || "—"}</td>
                      <td className="meta">{reportLabel(a.report)}</td>
                      <td className="meta">{a.tool_assigned || "—"}</td>
                      <td className="meta">
                        {a.builder_tag || a.grok_counterpart || "—"}
                      </td>
                      <td className="meta">
                        {flowSummaries[a.id] ? (
                          <Link href={`/agent-team/${a.id}`}>
                            {flowSummaries[a.id].nodes}
                            {flowSummaries[a.id].state === "draft" ? "（下書き）" : ""}
                          </Link>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>
                        {flowforgeOpenUrl(a) ? (
                          <a
                            href={flowforgeOpenUrl(a)}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={
                              a.flowforge_share_url
                                ? "閲覧専用（外部ブラウザOK）"
                                : "編集は作成アカウントで。同期失敗なら詳細の案内を見て"
                            }
                          >
                            {flowforgeOpenLabel(a)} ↗
                          </a>
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  ))}
                        </>
                      )}
                    </tbody>
                  );
                })}
              </table>
            </div>
          </section>
          </PhoneFold>

          {ledger ? (
            <PhoneFold id="fold-chronicle" title="年代記" hint="チームの歴史">
              <ChroniclePanel ledger={ledger} />
            </PhoneFold>
          ) : null}
        </>
      ) : null}

      {tab === "org" ? (
        <section className="home-section" aria-label="組織紹介">
          <div id="builder" className="ab-builder-howto" role="note">
            <strong>ビルダーの使い方</strong>
            <ol>
              <li>
                下の枠の上の方の <b>「▶ 説明を再生」</b> を押すと、社員が1体ずつ紹介される動きが始まります（約4分）。初めて開いた時は自動で始まることもあります。
              </li>
              <li>再生中は、スペースで一時停止・矢印キーで前後・「スキップ」で閉じます。</li>
              <li>組織図の社員を押すと、その社員の仕事が見られます。</li>
            </ol>
          </div>
          <p className="ab-diff-line">
            <strong>ビルダー</strong>＝考え方の叩き台（いけともさんの Agent Team Builder で作った編成の参考）／
            <strong>下の組織図</strong>＝今の実際（registry と flow.json から毎回作る）。
          </p>
          <div className="ab-builder-wide">
            <div>
              <iframe
                className="ab-builder-frame"
                src={builderUrl}
                title={`Agent Team Builder（${builderTitle || "編成の叩き台"}）`}
                loading="lazy"
                referrerPolicy="no-referrer"
                sandbox="allow-scripts allow-same-origin allow-popups"
              />
              <p className="meta" style={{ marginTop: 6 }}>
                <a className="ab-btn" href={builderUrl} target="_blank" rel="noopener noreferrer">
                  ビルダーで開く ↗
                </a>{" "}
                表示されない時はこのボタンで開いてください（ビルダー側の都合で埋め込めなくなる事があります）。
              </p>
            </div>
          </div>
          <div className="ab-builder-now">
            <div>
              <h2 style={{ fontSize: "1rem", margin: "0 0 8px" }}>今の組織図（{departments.length}室・{agents.length}人）</h2>
              <OrgMotion org={org} agents={agents} departments={departments} orcaBots={orcaBots} flowSummaries={flowSummaries} onAdvisorTab={(t) => setTab(t as Tab)} compact {...ORG_LABELS} />
            </div>
          </div>
        </section>
      ) : null}

      {tab === "grok" ? (
        <>
          <p className="at-hint">
            この欄は {grok.updated} の登録のままです。いまの分担は、上の<a href="#fold-structure">「チームの構成」</a>を見てください。
          </p>
          <p className="at-hint">{grok.note}</p>

          {grok.pillars.length ? (
            <section className="home-section">
              <div className="home-section-head">
                <h2 style={{ fontSize: "1.08rem", margin: 0 }}>AI三柱</h2>
              </div>
              <div className="at-pillars">
                {grok.pillars.map((p) => (
                  <div key={p.id} className="at-pillar">
                    <strong>{p.name}</strong>
                    <span className="meta">{p.role}</span>
                    {p.note ? <span className="meta">{p.note}</span> : null}
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          <section className="home-section">
            <div className="home-section-head">
              <h2 style={{ fontSize: "1.08rem", margin: 0 }}>
                Grok 組織図（{grok.departments.length}部署）
              </h2>
            </div>
            <div className="at-org">
              {grok.departments.map((d) => {
                const list = grokByDept.get(d.id) || [];
                return (
                  <div key={d.id} className="at-org-col">
                    <h3>
                      {d.name}
                      <span className="at-org-n">{list.length}</span>
                    </h3>
                    <p className="at-org-meta meta">
                      {[d.genre_name, d.exec_level || d.channel]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                    <ul>
                      {list.map((b) => (
                        <li key={b.id}>
                          <span className="at-org-name">
                            {b.code && b.code !== "—" ? `${b.code} ` : ""}
                            {b.name}
                          </span>
                          <span className="meta at-org-work">{b.work}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })}
            </div>
          </section>

          <section className="home-section">
            <div className="home-section-head">
              <h2 style={{ fontSize: "1.08rem", margin: 0 }}>社員一覧</h2>
              <span className="meta">{grokBotsFiltered.length}件</span>
            </div>
            <div className="at-filters">
              <label>
                ジャンル{" "}
                <select
                  value={genreFilter}
                  onChange={(e) => setGenreFilter(e.target.value)}
                >
                  <option value="すべて">すべて</option>
                  {genres.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                部署{" "}
                <select
                  value={grokDeptFilter}
                  onChange={(e) => setGrokDeptFilter(e.target.value)}
                >
                  <option value="すべて">すべて</option>
                  {grok.departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}（{d.bot_count}）
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="at-table-wrap">
              <table className="at-table">
                <thead>
                  <tr>
                    <th>コード</th>
                    <th>名前</th>
                    <th>ジャンル</th>
                    <th>部署</th>
                    <th>種別</th>
                    <th>実施内容</th>
                    <th>スケジュール</th>
                    <th>Drive</th>
                  </tr>
                </thead>
                <tbody>
                  {grokBotsFiltered.map((b) => (
                    <tr key={b.id}>
                      <td className="meta">{b.code || "—"}</td>
                      <td>
                        <strong>{b.name}</strong>
                      </td>
                      <td className="meta">{b.genre_name || "—"}</td>
                      <td className="meta">{b.department_name}</td>
                      <td className="meta">{b.kind || "—"}</td>
                      <td>{b.work || "—"}</td>
                      <td className="meta">{b.schedule || "—"}</td>
                      <td className="meta">{b.drive_target || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      ) : null}

      {tab === "relation" ? (
        grokOrca ? (
          <RelationView data={grokOrca} filter={relFilter} onFilter={setRelFilter} />
        ) : (
          <p className="at-hint">関係表のデータがまだありません（sync を実行してください）。</p>
        )
      ) : null}

      {tab === "map" ? (
        <>
          <p className="at-hint">
            {grok.note ||
              "対応表は全件（対応あり／AIのみ／Grokのみ）。〔Grok:◯◯〕は置き換えではなく並べて比較する相手。"}
            {" "}
            <strong>Mac側ツイン</strong>
            ＝実行の正は対応Grok／AI社員は見守り・検収・補給・Slack（二重実行しない）。
            {grok.mixup_doc ? ` 詳細: ${grok.mixup_doc}` : null}
          </p>
          <div className="at-counts" aria-label="対応表フィルタ">
            {(
              [
                ["すべて", mapCounts.all],
                ["対応あり", mapCounts.paired],
                ["AIのみ", mapCounts.ai_only],
                ["Grokのみ", mapCounts.grok_only],
              ] as const
            ).map(([label, n]) => (
              <button
                key={label}
                type="button"
                className={`at-count ${mapFilter === label ? "is-on" : ""}`}
                onClick={() => setMapFilter(label)}
              >
                <span>{label}</span>
                <strong>{n}</strong>
              </button>
            ))}
          </div>
          <section className="home-section">
            <div className="home-section-head">
              <h2 style={{ fontSize: "1.08rem", margin: 0 }}>
                AIエージェントチーム ↔ Grok Bot
              </h2>
              <span className="meta">{mappingsFiltered.length}行</span>
            </div>
            <div className="at-table-wrap">
              <table className="at-table">
                <thead>
                  <tr>
                    <th>側</th>
                    <th>AI社員</th>
                    <th>印</th>
                    <th>種別</th>
                    <th>対応 Grok</th>
                    <th>役割／実施</th>
                  </tr>
                </thead>
                <tbody>
                  {mappingsFiltered.map((m, i) => {
                    const rowKey =
                      m.side === "grok_only"
                        ? `g-${m.grok_ids[0] || i}`
                        : `a-${m.agent_id || i}`;
                    return (
                      <tr
                        key={rowKey}
                        className={
                          m.side === "grok_only"
                            ? "at-map-grok-only"
                            : m.side === "ai_only"
                              ? "at-map-ai-only"
                              : undefined
                        }
                      >
                        <td>
                          <span
                            className={`at-map-side at-map-side-${m.side || "paired"}`}
                          >
                            {mappingSideLabel(m.side || "paired")}
                          </span>
                        </td>
                        <td>
                          {m.side === "grok_only" ? (
                            <span className="at-map-missing">AI社員対応なし</span>
                          ) : (
                            <Link href={`/agent-team/${m.agent_id}`}>
                              {m.agent_id} {m.agent_name}
                            </Link>
                          )}
                        </td>
                        <td>
                          {m.builder_tag ? (
                            <span className="at-tag">{m.builder_tag}</span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="meta">{mixupKindLabel(m.mixup_kind)}</td>
                        <td>
                          {m.side === "ai_only" ? (
                            <span className="at-map-missing">Grok対応なし</span>
                          ) : m.mixup_kind === "lane" ? (
                            <span className="meta">全Grok／比較レーン</span>
                          ) : m.grok_labels.length ? (
                            <>
                              {m.grok_labels.join(" · ")}
                              {m.grok_department ? (
                                <span className="meta">
                                  {" "}
                                  （{m.grok_department}）
                                </span>
                              ) : null}
                            </>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="meta">{m.role_split || "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      ) : null}

      {tab === "perms" ? (
        <>
          <p className="at-hint">
            {permissionsMeta?.note ||
              "各社員が何ができるか・サイトID／パスワードに触れるかを俯瞰します。値は表示しません。"}
            {permissionsMeta?.yaml ? (
              <>
                {" "}
                正本: <code>{permissionsMeta.yaml}</code>
              </>
            ) : null}
            {permissionsMeta?.doc ? (
              <>
                {" · "}
                <code>{permissionsMeta.doc}</code>
              </>
            ) : null}
          </p>
          {permissionsMeta?.defaults?.grok?.secrets_note ? (
            <p className="at-hint">
              Grok 既定: {permissionsMeta.defaults.grok.secrets_note}
            </p>
          ) : null}

          <div className="at-counts" aria-label="権限ビュー切替">
            {(
              [
                ["ai", "AI社員", agents.length],
                ["grok", "Grok Bot", grok.bots.length],
                [
                  "site",
                  "サイトログインあり",
                  (permissionsMeta?.site_login_agent_ids?.length || 0) +
                    (permissionsMeta?.site_login_bot_ids?.length || 0),
                ],
              ] as const
            ).map(([id, label, n]) => (
              <button
                key={id}
                type="button"
                className={`at-count ${permsSide === id ? "is-on" : ""}`}
                onClick={() => setPermsSide(id)}
              >
                <span>{label}</span>
                <strong>{n}</strong>
              </button>
            ))}
          </div>

          {permsSide === "ai" || permsSide === "site" ? (
            <section className="home-section">
              <div className="home-section-head">
                <h2 style={{ fontSize: "1.08rem", margin: 0 }}>
                  {permsSide === "site"
                    ? "サイト／ログインに触れる AI社員"
                    : "AI社員の実行権限"}
                </h2>
                <span className="meta">
                  {permsSide === "site"
                    ? agents.filter((a) => a.permissions?.has_site_logins).length
                    : agents.length}
                  件
                </span>
              </div>
              <div className="at-table-wrap">
                <table className="at-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>名前</th>
                      <th>できること</th>
                      <th>手段（抜粋）</th>
                      <th>サイト／ログイン</th>
                      <th>envキー</th>
                      <th>人が確かめる</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(permsSide === "site"
                      ? agents.filter((a) => a.permissions?.has_site_logins)
                      : sortAgents(agents)
                    ).map((a) => {
                      const p = a.permissions;
                      const methods = (p?.methods || [])
                        .filter((m) => (m.level || "").trim())
                        .slice(0, 4);
                      return (
                        <tr key={a.id}>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.id}</Link>
                          </td>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.name}</Link>
                          </td>
                          <td>{p?.can_do || a.summary || "—"}</td>
                          <td className="meta">
                            {p && !p.methods_filled ? (
                              <span className="at-perm-stub">CLAUDE未記入</span>
                            ) : methods.length ? (
                              <ul className="at-perm-methods">
                                {methods.map((m) => (
                                  <li key={m.name}>
                                    <span
                                      className={permissionLevelClass(m.level)}
                                    >
                                      {m.level || "—"}
                                    </span>{" "}
                                    {m.name}
                                    {m.detail ? (
                                      <span className="meta">
                                        {" "}
                                        — {m.detail}
                                      </span>
                                    ) : null}
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              "—"
                            )}
                          </td>
                          <td>
                            {p?.has_site_logins ? (
                              <span className="at-perm-site">
                                {p.site_logins_summary}
                              </span>
                            ) : (
                              <span className="meta">なし</span>
                            )}
                          </td>
                          <td className="meta">
                            {(p?.env_keys || []).length
                              ? p!.env_keys.join(" · ")
                              : "—"}
                          </td>
                          <td className="meta">{p?.human_gate || "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          ) : null}

          {permsSide === "grok" || permsSide === "site" ? (
            <section className="home-section">
              <div className="home-section-head">
                <h2 style={{ fontSize: "1.08rem", margin: 0 }}>
                  {permsSide === "site"
                    ? "サイト／ログイン例外の Grok Bot"
                    : "Grok Bot の実行権限"}
                </h2>
                <span className="meta">
                  {permsSide === "site"
                    ? grok.bots.filter((b) => b.permissions?.has_site_logins)
                        .length
                    : grok.bots.length}
                  件
                </span>
              </div>
              {permsSide === "site" &&
              !grok.bots.some((b) => b.permissions?.has_site_logins) ? (
                <p className="meta">
                  現時点でサイトID／パスワードを渡している Grok Bot
                  はありません（既定どおり Orca・Mac 側のみ）。
                </p>
              ) : (
                <div className="at-table-wrap">
                  <table className="at-table">
                    <thead>
                      <tr>
                        <th>コード</th>
                        <th>名前</th>
                        <th>できること</th>
                        <th>実行レベル</th>
                        <th>秘密ポリシー</th>
                        <th>サイト／ログイン</th>
                        <th>人が確かめる</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(permsSide === "site"
                        ? grok.bots.filter((b) => b.permissions?.has_site_logins)
                        : grok.bots
                      ).map((b) => {
                        const p = b.permissions;
                        return (
                          <tr key={b.id}>
                            <td className="meta">{b.code || "—"}</td>
                            <td>
                              <strong>{b.name}</strong>
                            </td>
                            <td>{p?.can_do || b.work || "—"}</td>
                            <td className="meta">
                              {p?.exec_level || b.exec_level || "—"}
                            </td>
                            <td className="meta">
                              {p?.secrets_policy || "none"}
                            </td>
                            <td>
                              {p?.has_site_logins ? (
                                <span className="at-perm-site">
                                  {p.site_logins_summary}
                                </span>
                              ) : (
                                <span className="meta">なし</span>
                              )}
                            </td>
                            <td className="meta">{p?.human_gate || "—"}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          ) : null}
        </>
      ) : null}

      {tab === "ops" ? (
        <>
          <p className="at-hint">
            {opsMeta?.note ||
              "友利さん／いけとも資料の合図4種・手順書・報告先を一覧します。"}
            {opsMeta?.yaml ? (
              <>
                {" "}
                メタ: <code>{opsMeta.yaml}</code>
              </>
            ) : null}
            {opsMeta?.doc ? (
              <>
                {" · "}
                <code>{opsMeta.doc}</code>
              </>
            ) : null}
          </p>

          {opsMeta?.trigger_kinds?.length ? (
            <p className="at-legend" aria-label="合図4種の凡例">
              <span className="at-legend-title">合図4種</span>
              {opsMeta.trigger_kinds.map((k) => (
                <span
                  key={k.id}
                  className="at-legend-item"
                  title={k.meaning || ""}
                >
                  <span className={`at-trig at-trig-${k.id}`}>
                    {k.short || k.label}
                  </span>
                  <span className="at-legend-mean">{k.meaning}</span>
                </span>
              ))}
            </p>
          ) : null}

          <div className="at-counts" aria-label="運用ビュー切替">
            {(
              [
                ["triggers", "合図", agents.length],
                ["procedures", "手順書", agents.length],
                ["reports", "報告先", agents.length],
              ] as const
            ).map(([id, label, n]) => (
              <button
                key={id}
                type="button"
                className={`at-count ${opsView === id ? "is-on" : ""}`}
                onClick={() => setOpsView(id)}
              >
                <span>{label}</span>
                <strong>{n}</strong>
              </button>
            ))}
          </div>

          <div className="at-filters">
            <label>
              合図種別{" "}
              <select
                value={opsKindFilter}
                onChange={(e) => setOpsKindFilter(e.target.value)}
              >
                <option value="すべて">すべて</option>
                {(opsMeta?.trigger_kinds || []).map((k) => (
                  <option key={k.id} value={k.id}>
                    {k.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              主報告{" "}
              <select
                value={opsReportFilter}
                onChange={(e) => setOpsReportFilter(e.target.value)}
              >
                <option value="すべて">すべて</option>
                <option value="report">#report</option>
                <option value="consult">#consult</option>
                <option value="ops">#ops</option>
              </select>
            </label>
          </div>

          {opsView === "triggers" ? (
            <section className="home-section">
              <div className="home-section-head">
                <h2 style={{ fontSize: "1.08rem", margin: 0 }}>
                  いつ動くか（合図）
                </h2>
                <span className="meta">{opsAgentsFiltered.length}件</span>
              </div>
              <div className="at-table-wrap">
                <table className="at-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>名前</th>
                      <th>合図（4種）</th>
                      <th>具体的に動くとき</th>
                      <th>registry</th>
                    </tr>
                  </thead>
                  <tbody>
                    {opsAgentsFiltered.map((a) => {
                      const o = a.ops;
                      return (
                        <tr key={a.id}>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.id}</Link>
                          </td>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.name}</Link>
                          </td>
                          <td>
                            {(o?.trigger_kinds || [])
                              .filter((t) => t.on)
                              .map((t) => (
                                <span
                                  key={t.id}
                                  className={`at-trig at-trig-${t.id}`}
                                  title={t.detail || ""}
                                >
                                  {triggerKindLabel(
                                    t.id,
                                    opsMeta?.trigger_kinds
                                  )}
                                </span>
                              ))}
                            {!o?.trigger_kinds_on?.length ? (
                              <span className="at-perm-stub">未記入</span>
                            ) : null}
                          </td>
                          <td>{o?.when || a.schedule || "—"}</td>
                          <td className="meta">
                            {[a.trigger, a.schedule].filter(Boolean).join(" · ") ||
                              "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          ) : null}

          {opsView === "procedures" ? (
            <section className="home-section">
              <div className="home-section-head">
                <h2 style={{ fontSize: "1.08rem", margin: 0 }}>手順書リンク</h2>
                <span className="meta">{opsAgentsFiltered.length}件</span>
              </div>
              <div className="at-table-wrap">
                <table className="at-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>名前</th>
                      <th>手順・フロー</th>
                    </tr>
                  </thead>
                  <tbody>
                    {opsAgentsFiltered.map((a) => {
                      const procs = a.ops?.procedures || [];
                      return (
                        <tr key={a.id}>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.id}</Link>
                          </td>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.name}</Link>
                          </td>
                          <td>
                            {procs.length ? (
                              <ul className="at-proc-list">
                                {procs.map((p) => (
                                  <li key={`${p.kind}-${p.title}-${p.path}`}>
                                    {p.url ? (
                                      <a
                                        href={p.url}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                      >
                                        {p.title}
                                        {p.kind === "flowforge" ? " ↗" : ""}
                                      </a>
                                    ) : (
                                      <span>{p.title}</span>
                                    )}
                                    {p.path && p.kind !== "flowforge" ? (
                                      <span className="meta">
                                        {" "}
                                        <code>{p.path.split("/").slice(-2).join("/")}</code>
                                      </span>
                                    ) : null}
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          ) : null}

          {opsView === "reports" ? (
            <section className="home-section">
              <div className="home-section-head">
                <h2 style={{ fontSize: "1.08rem", margin: 0 }}>報告先</h2>
                <span className="meta">{opsAgentsFiltered.length}件</span>
              </div>
              {opsMeta?.slack_channels ? (
                <p className="at-hint">
                  {Object.entries(opsMeta.slack_channels).map(([id, ch]) => (
                    <span key={id} style={{ marginRight: 12 }}>
                      <strong>{ch.label || `#${id}`}</strong>
                      {ch.meaning ? ` — ${ch.meaning}` : ""}
                    </span>
                  ))}
                </p>
              ) : null}
              <div className="at-table-wrap">
                <table className="at-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>名前</th>
                      <th>主報告</th>
                      <th>チャンネル</th>
                      <th>CLAUDE 報告先</th>
                    </tr>
                  </thead>
                  <tbody>
                    {opsAgentsFiltered.map((a) => {
                      const o = a.ops;
                      return (
                        <tr key={a.id}>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.id}</Link>
                          </td>
                          <td>
                            <Link href={`/agent-team/${a.id}`}>{a.name}</Link>
                          </td>
                          <td>
                            <span className="at-report-ch">
                              {reportLabel(o?.primary_report || a.report || "")}
                            </span>
                          </td>
                          <td className="meta">
                            {(o?.report_channels || []).length
                              ? o!.report_channels
                                  .map((c) => reportChannelLabel(c))
                                  .join(" · ")
                              : "—"}
                          </td>
                          <td>
                            {(o?.reports || []).length ? (
                              <ul className="at-proc-list">
                                {o!.reports.map((r) => (
                                  <li key={`${r.kind}-${r.destination}`}>
                                    <span className="meta">{r.kind}</span>
                                    {" → "}
                                    {r.destination}
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              <span className="meta">（§4 未記入／registryのみ）</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          ) : null}

          <section className="home-section">
            <div className="home-section-head">
              <h2 style={{ fontSize: "1.08rem", margin: 0 }}>
                Grok Bot（参考・スケジュール／ch）
              </h2>
              <span className="meta">{grok.bots.length}件</span>
            </div>
            <div className="at-table-wrap">
              <table className="at-table">
                <thead>
                  <tr>
                    <th>コード</th>
                    <th>名前</th>
                    <th>合図</th>
                    <th>スケジュール</th>
                    <th>チャンネル</th>
                    <th>paste</th>
                  </tr>
                </thead>
                <tbody>
                  {grok.bots.map((b) => {
                    const o = b.ops;
                    const paste = (o?.procedures || []).find(
                      (p) => p.kind === "paste"
                    );
                    return (
                      <tr key={b.id}>
                        <td className="meta">{b.code || "—"}</td>
                        <td>
                          <strong>{b.name}</strong>
                        </td>
                        <td className="meta">
                          {o?.trigger_kinds_label || "—"}
                        </td>
                        <td className="meta">{o?.when || b.schedule || "—"}</td>
                        <td className="meta">{b.channel || "—"}</td>
                        <td className="meta">
                          {paste?.url ? (
                            <a
                              href={paste.url}
                              target="_blank"
                              rel="noopener noreferrer"
                            >
                              paste ↗
                            </a>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      ) : null}
      {tab === "maturity" ? <div id="maturity">{maturity}</div> : null}
      {tab === "activity" ? <div id="activity">{activity}</div> : null}
      <details className="at-source">
        <summary>この画面の元データ</summary>
      <p className="sub">
        Orca の AI 社員と Grok Bot を横並びで俯瞰します。工程は社員フォルダの <strong>flow.json</strong>（会話で直す）、
        作るのは <strong>Orca（Claude Code）</strong>、FlowForge は読むだけの保管です。
      </p>
      <details className="ab-headmeta">
        <summary>
          <FreshnessBadge updated={updated} checkedAt={checkedAt} days={updatedDays} />
          <span className="ab-headmeta-more">詳しく</span>
        </summary>
        <p className="meta">
          <a href={builderUrl} target="_blank" rel="noopener noreferrer">
            ビルダー参考: {builderTitle || "編成の叩き台"} ↗
          </a>
          {" · "}
          <span title="組織図の正は agents_registry → 本画面。ビルダー共有は編成の参考">組織図の正＝registry</span>
          {grok.updated ? ` · Grok正本: ${grok.updated}` : null}
          {permissionsUpdated ? ` · 権限正本: ${permissionsUpdated}` : null}
        </p>
      </details>
      </details>
    </>
  );
}

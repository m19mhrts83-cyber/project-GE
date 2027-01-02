import Link from "next/link";
import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import {
  ISSUE_STATE_LABEL,
  MISSION_STATE_LABEL,
  SCOPE_LABEL,
  buildMissions,
  filterMissions,
  isScopeFilter,
  isStateFilter,
  parseMissionIndex,
  type ConclusionRow,
  type IssueState,
  type IssueView,
  type MissionState,
  type MissionView,
  type ScopeFilter,
  type StateFilter,
} from "@/lib/missions";

export const dynamic = "force-dynamic";
export const metadata = { title: "ミッションの結論｜Jarvis" };

const COLS = "id,decided_at,action,employee,target_id,subject,final_text,review_on,payload";
const LIMIT = 1000;
const MISSION_TONE: Record<MissionState, string> = { open: "warn", partly: "warn", concluded: "ok", dropped: "info" };
const ISSUE_TONE: Record<IssueState, string> = { active: "ok", not_started: "info", expired: "attention", revoked: "info", unreadable: "attention" };
const STATE_TABS: [StateFilter, string][] = [["active", "有効"], ["open", "協議中"], ["all", "すべて"]];
const SCOPE_TABS: [ScopeFilter, string][] = [["all", "範囲すべて"], ["standing", "次回も"], ["once", "今回だけ"]];

async function load() {
  const sb = createServiceClient();
  if (!sb) return { error: "Supabase が未設定のため読めません。" };
  const [meta, rows] = await Promise.all([
    sb.from("sync_meta").select("value").eq("key", "mission_index").maybeSingle(),
    sb.from("owner_decisions").select(COLS).eq("target_type", "mission").order("id", { ascending: false }).limit(LIMIT),
  ]);
  if (meta.error || rows.error) return { error: "判断ログか対応表を読めませんでした。時間をおいて開き直してください。" };
  if ((rows.data || []).length >= LIMIT) return { error: "結論の行が多すぎて、全部は読めませんでした。" };
  const index = parseMissionIndex(meta.data?.value);
  if (!index) return { error: "ミッションの対応表がまだ無いか、形が違います。" };
  return buildMissions(index, (rows.data || []) as ConclusionRow[], Date.now());
}

function href(state: StateFilter, scope: ScopeFilter): string {
  const q = new URLSearchParams();
  if (state !== "active") q.set("state", state);
  if (scope !== "all" && state !== "open") q.set("scope", scope);
  const s = q.toString();
  return s ? `/missions?${s}` : "/missions";
}

const md = (day: string) => (day ? `${Number(day.slice(5, 7))}/${Number(day.slice(8, 10))}` : "");

function Issue({ i }: { i: IssueView }) {
  const state = i.state === "active" ? i.label || ISSUE_STATE_LABEL.active : ISSUE_STATE_LABEL[i.state];
  const facts = [
    `${md(i.decidedOn)} に決定`,
    i.validUntil && `期限 ${md(i.validUntil)} まで`,
    i.reviewOn && `見直し ${md(i.reviewOn)}`,
    i.condition && `条件: ${i.condition}`,
    i.area && `範囲: ${i.area}`,
  ].filter(Boolean);
  return (
    <div className="mission-issue">
      <header className="cursor-usage-head">
        <h3>{i.title}</h3>
        <span className={`cursor-usage-badge tone-${ISSUE_TONE[i.state]}`}>{`${state}・${SCOPE_LABEL[i.scope]}`}</span>
      </header>
      <p className="mission-text">「{i.text}」</p>
      {i.note ? <p className="meta">※{i.note}</p> : null}
      <p className="meta">{facts.join(" · ")}</p>
      <details>
        <summary>裏づけ</summary>
        <p className="meta">
          {[
            i.no.includes("-") && `番号 ${i.no}`,
            "決めた人 松野さん",
            i.relayedBy && `伝えた人 ${i.relayedBy}（代理）`,
            i.recordedBy && `記録 ${i.recordedBy}`,
            i.item && `アイテム${i.item}`,
            `判断${i.decisionId}`,
          ].filter(Boolean).join(" · ")}
        </p>
        {i.prev ? <p className="meta">前の版（{md(i.prev.decidedOn)}・判断{i.prev.id}）「{i.prev.text}」</p> : null}
      </details>
    </div>
  );
}

function Mission({ m }: { m: MissionView }) {
  const open = m.state === "open" || m.state === "partly";
  return (
    <section className="card mission-card" id={`m${m.no}`}>
      <header className="cursor-usage-head">
        <h2>{m.no} {m.title}</h2>
        <span className={`cursor-usage-badge tone-${MISSION_TONE[m.state]}`}>{MISSION_STATE_LABEL[m.state]}</span>
      </header>
      {m.aliases.length ? <p className="meta">別名: {m.aliases.join("・")}</p> : null}
      {m.issues.map((i) => <Issue key={i.key} i={i} />)}
      {open ? (
        <p className="mission-open">
          <b>{m.state === "open" ? "結論なし" : "まだ決まっていない所"}</b>
          {m.openNote ? `（${m.openNote}）` : ""}
        </p>
      ) : null}
      {m.restricted ? null : (
        <p className="meta mission-links">
          {m.threadUrl ? <a href={m.threadUrl} target="_blank" rel="noreferrer">元スレッド</a> : null}
          {m.docs.map((d) =>
            d.url
              ? <a key={d.label} href={d.url} target="_blank" rel="noreferrer">{d.label}</a>
              : <span key={d.label}>{d.label}（Mac の中）</span>)}
          {m.items.length ? <span>関連アイテム {m.items.join("・")}</span> : null}
        </p>
      )}
    </section>
  );
}

export default async function MissionsPage({ searchParams }: { searchParams: Promise<{ state?: string; scope?: string }> }) {
  const sp = await searchParams;
  const state: StateFilter = isStateFilter(sp.state) ? sp.state : "active";
  const scope: ScopeFilter = state !== "open" && isScopeFilter(sp.scope) ? sp.scope : "all";
  const d = await load();
  const missing = "error" in d ? [] : d.missions.filter((m) => m.state === "concluded" && !m.restricted && !m.issues.length).map((m) => m.no);
  const tab = (active: boolean, to: string, label: string) => (
    <Link key={to + label} href={to} className={active ? "mission-tab on" : "mission-tab"} aria-current={active ? "page" : undefined}>{label}</Link>
  );
  if ("error" in d) {
    return (
      <Shell active="/missions">
        <h1>ミッションの結論</h1>
        <p className="empty">{d.error}</p>
      </Shell>
    );
  }
  const shown = filterMissions(d.missions, state, scope);
  const active = d.missions.flatMap((m) => m.issues).filter((i) => i.state === "active").length;
  const open = d.missions.filter((m) => m.state === "open" || m.state === "partly").length;
  return (
    <Shell active="/missions">
      <h1>ミッションの結論</h1>
      <p className="sub">有効な決定 {active}件 ／ 協議中 {open}件。「　」は松野さんの言葉のまま、※は AI の補足です。</p>
      <nav className="mission-tabs" aria-label="状態">{STATE_TABS.map(([k, l]) => tab(k === state, href(k, scope), l))}</nav>
      {state === "open" ? null : (
        <nav className="mission-tabs" aria-label="適用範囲">{SCOPE_TABS.map(([k, l]) => tab(k === scope, href(state, k), l))}</nav>
      )}
      {shown.length > 1 ? (
        <nav className="mission-jump" aria-label="番号へ飛ぶ">{shown.map((m) => <a key={m.no} href={`#m${m.no}`} aria-label={`${m.no} ${m.title}`}>{m.no}</a>)}</nav>
      ) : null}
      {shown.length ? shown.map((m) => <Mission key={m.no} m={m} />) : <p className="empty">当てはまる物はありません。</p>}
      <p className="meta">
        決定が次の仕事で生かされた回数は、まだ測っていません。
        {d.unlinked ? ` 対応表に無い結論が${d.unlinked}件あり、ここには出していません。` : ""}
        {missing.length ? ` 締めたのに結論の行が無い物: ${missing.join("・")}。` : ""}
      </p>
    </Shell>
  );
}

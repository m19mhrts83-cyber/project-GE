import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { formatJstMmDdHm } from "@/lib/formatJst";
import {
  KIND_LABEL,
  MARK,
  NO_ROOM,
  STATES,
  STATE_LABEL,
  ago,
  countStates,
  groupByRoom,
  intervalLabel,
  isStale,
  latestRows,
  parseMeta,
  viewRow,
  type HeartbeatRow,
  type ViewRow,
} from "@/lib/scheduleWatch";

export const dynamic = "force-dynamic";
export const metadata = { title: "定時の見張り｜Jarvis" };

const COLS =
  "job_id,day,room,owner,kind,label,interval_min,runs,woke,fails,seen,last_run_at,last_result,next_due_at,state,streak_days,note";

function dayJst(offsetDays: number): string {
  return new Date(Date.now() + 9 * 3600_000 - offsetDays * 86_400_000).toISOString().slice(0, 10);
}

async function load() {
  const sb = createServiceClient();
  if (!sb) return null;
  // 収集は毎回その日の行を書く。日付の変わり目に備えて2日分を読み、新しい日の行だけ使う
  const [rows, meta] = await Promise.all([
    sb.from("schedule_heartbeats").select(COLS).eq("source", "collector").gte("day", dayJst(1)).limit(2000),
    sb.from("sync_meta").select("value").eq("key", "schedule_watch_meta").maybeSingle(),
  ]);
  return {
    error: rows.error?.message || meta.error?.message || null,
    rows: latestRows((rows.data || []) as HeartbeatRow[]),
    meta: parseMeta(meta.data?.value as string | undefined),
  };
}

const KIND_ERR: Record<string, string> = { orca: "Orca 定時", gha: "GitHub", launchd: "Mac の launchd", writer: "各室の書き込み", supabase: "表への保存" };

function Row({ r, now }: { r: ViewRow; now: number }) {
  const bits = [
    r.last_run_at ? `最終 ${formatJstMmDdHm(r.last_run_at)}（${ago(r.last_run_at, now)}）` : "最終 —",
    r.runs ? `今日 ${r.runs}回` : null,
    r.seen != null ? `見た ${r.seen}件` : null,
    r.next_due_at ? `次 ${formatJstMmDdHm(r.next_due_at)}` : null,
  ].filter(Boolean);
  const tags = [KIND_LABEL[r.kind || ""] || "", intervalLabel(r.interval_min), r.owner || ""].filter(Boolean);
  return (
    <li style={{ display: "flex", gap: 10, padding: "9px 0", borderTop: "1px solid color-mix(in srgb, var(--muted) 22%, transparent)" }}>
      <span aria-label={STATE_LABEL[r.shown]} title={STATE_LABEL[r.shown]} style={{ fontSize: 18, lineHeight: "22px", flex: "none" }}>
        {MARK[r.shown]}
      </span>
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ fontSize: 15, lineHeight: 1.45, overflowWrap: "anywhere" }}>{r.label || r.job_id}</div>
        <div style={{ fontSize: 14, lineHeight: 1.5, fontWeight: r.shown === "green" || r.shown === "white" ? 400 : 600 }}>{r.why}</div>
        <div className="sub" style={{ fontSize: 13, lineHeight: 1.5, margin: 0, overflowWrap: "anywhere" }}>
          {bits.join("・")}
        </div>
        <div className="sub" style={{ fontSize: 13, lineHeight: 1.5, margin: 0, overflowWrap: "anywhere" }}>
          {tags.join("・")}
        </div>
      </div>
    </li>
  );
}

export default async function ScheduleWatchPage() {
  const d = await load();
  if (!d) {
    return (
      <Shell active="/schedule-watch">
        <h1>定時の見張り</h1>
        <p className="empty">Supabase が未設定のため読めません。</p>
      </Shell>
    );
  }
  const now = Date.now();
  const stale = isStale(d.meta.collected_at, now);
  const rows = d.rows.map((r) => viewRow(r, stale));
  const counts = countStates(rows);
  const groups = groupByRoom(rows, d.meta.rooms || {});
  const errors = Object.keys(d.meta.errors || {});
  const overdue = d.meta.oneshot_overdue || 0;

  return (
    <Shell active="/schedule-watch">
      <h1>定時の見張り</h1>
      <p className="sub">
        全室の定時（Orca・GitHub・Mac）が動いているかを、Mac が30分ごとに外から集めています（AI は使いません）。Slack には流しません。
      </p>
      {d.error ? <p className="empty">読み込みに失敗: {d.error}</p> : null}

      <section className="card" style={{ padding: "12px 14px", margin: "12px 0" }}>
        <div className="sub" style={{ fontSize: 13 }}>全{rows.length}本</div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "6px 16px", marginTop: 4 }}>
          {STATES.map((s) => (
            <span key={s} style={{ whiteSpace: "nowrap", fontSize: 15 }}>
              <span style={{ fontSize: 20, fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
                {MARK[s]} {counts[s]}
              </span>{" "}
              <span className="sub" style={{ fontSize: 13 }}>{STATE_LABEL[s]}</span>
            </span>
          ))}
        </div>
        <div className="sub" style={{ fontSize: 13, marginTop: 6 }}>
          最後に集めた時刻 {d.meta.collected_at ? `${formatJstMmDdHm(d.meta.collected_at)}（${ago(d.meta.collected_at, now)}）` : "—"}
        </div>
      </section>

      {stale ? (
        <p className="card" role="alert" style={{ padding: "10px 14px", fontSize: 15, fontWeight: 600 }}>
          ⚫ Mac の収集が止まっています（最後は {ago(d.meta.collected_at, now)}）。下の状態は確かめられていないので、⚫として出しています。
        </p>
      ) : null}
      {!stale && errors.length ? (
        <p className="card" role="alert" style={{ padding: "10px 14px", fontSize: 14 }}>
          🟡 今回集められなかった所: {errors.map((k) => KIND_ERR[k] || k).join("・")}（前回の値を出しています）
        </p>
      ) : null}
      {rows.length === 0 ? <p className="empty">まだ記録がありません。</p> : null}

      {groups.map((g) => (
        <details key={g.room} open={g.worst !== "green" && g.worst !== "white"} className="card" style={{ padding: "4px 14px", marginBottom: 8 }}>
          <summary style={{ cursor: "pointer", padding: "10px 0", fontSize: 16, minHeight: 44, display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: "2px 10px" }}>
            <strong>
              {MARK[g.worst]} {g.room}
              {g.name ? ` ${g.name}` : ""}
            </strong>
            <span className="sub" style={{ fontSize: 14, whiteSpace: "nowrap" }}>
              {STATES.filter((s) => g.counts[s] > 0)
                .map((s) => `${MARK[s]}${g.counts[s]}`)
                .join(" ")}
            </span>
          </summary>
          {g.room === NO_ROOM ? (
            <p className="sub" style={{ fontSize: 13, margin: "0 0 6px" }}>
              持ち主の室が決まっていない定時です。室が決まったら config/schedule_watch.yaml の owners に足します。
            </p>
          ) : null}
          <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
            {g.rows.map((r) => (
              <Row key={r.job_id} r={r} now={now} />
            ))}
          </ul>
        </details>
      ))}

      <p className="sub" style={{ fontSize: 13, lineHeight: 1.7, margin: "14px 0 24px" }}>
        {overdue > 0 ? `期限を過ぎても走っていない1回きりの定時が ${overdue}本あります。` : ""}
        🟡は「見た件数0が3日続いた」か「事前チェックつきで14日間1回も起きていない」。⚫は「予定を過ぎても走っていない」。⚫と🔴は、ラス隊長の「異常→1手で直す」に載ります。
      </p>
    </Shell>
  );
}

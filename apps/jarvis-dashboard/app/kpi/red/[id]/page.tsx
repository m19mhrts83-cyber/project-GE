import Shell from "@/components/Shell";
import { createServiceClient } from "@/lib/supabase/admin";
import { formatJstMmDdHm } from "@/lib/formatJst";
import {
  CHANNEL_LABEL,
  STAGE_LABEL,
  STAGE_MARK,
  jstToday,
  mmdd,
  parseLineDays,
  viewSignal,
  type RedSignalRow,
  type Stage,
  type StageRow,
} from "@/lib/redStreaks";

export const dynamic = "force-dynamic";
export const metadata = { title: "続いている赤の詳細｜Jarvis" };

type EventRow = {
  ts: string;
  day: string;
  posted_at: string | null;
  color: "red" | "yellow" | "green" | "white";
  line: string | null;
  channel: string | null;
  permalink: string | null;
  poster: string | null;
  replies: { ts?: string; who?: string; text?: string }[] | null;
};

type LogRow = { stage: Stage | null; next_look_on: string | null; by_name: string | null; note: string | null; created_at: string };

const COLOR_MARK: Record<EventRow["color"], string> = { red: "🔴", yellow: "🟡", green: "🟢", white: "⚪" };

export default async function RedSignalDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const sb = createServiceClient();
  if (!sb || !/^[0-9a-f]{12}$/.test(id)) {
    return (
      <Shell active="/kpi">
        <h1>続いている赤</h1>
        <p className="empty">{sb ? "この信号は見つかりません。" : "Supabase が未設定のため読めません。"}</p>
      </Shell>
    );
  }
  const [sig, st, ev, log, meta] = await Promise.all([
    sb.from("red_signals").select("*").eq("id", id).maybeSingle(),
    sb.from("red_signal_stage").select("signal_id,stage,next_look_on,updated_by,note,updated_at").eq("signal_id", id).maybeSingle(),
    sb
      .from("red_signal_events")
      .select("ts,day,posted_at,color,line,channel,permalink,poster,replies")
      .eq("signal_id", id)
      .order("ts", { ascending: false })
      .limit(500),
    sb.from("red_signal_stage_log").select("stage,next_look_on,by_name,note,created_at").eq("signal_id", id).order("created_at", { ascending: false }).limit(100),
    sb.from("sync_meta").select("value").eq("key", "red_streak_settings").maybeSingle(),
  ]);
  const row = sig.data as RedSignalRow | null;
  if (!row) {
    return (
      <Shell active="/kpi">
        <p className="meta">
          <a href="/kpi/red">← 続いている赤へ</a>
        </p>
        <h1>続いている赤</h1>
        <p className="empty">この信号は見つかりません{sig.error ? `（${sig.error.message}）` : ""}。</p>
      </Shell>
    );
  }
  const today = jstToday(Date.now());
  const lineDays = parseLineDays(meta.data?.value as string | undefined);
  const v = viewSignal(row, (st.data as StageRow | null) || undefined, today, lineDays);
  const events = (ev.data || []) as EventRow[];
  const byDay = new Map<string, EventRow[]>();
  for (const e of events) byDay.set(e.day, [...(byDay.get(e.day) || []), e]);
  const logs = (log.data || []) as LogRow[];
  const actions = events.filter((e) => e.replies && e.replies.length);

  return (
    <Shell active="/kpi">
      <p className="meta">
        <a href="/kpi/red">← 続いている赤へ</a>
      </p>
      <h1>{v.title}</h1>
      <section className="card" style={{ padding: "12px 14px", margin: "12px 0" }}>
        <p style={{ fontSize: 16, margin: "0 0 6px" }}>
          {STAGE_MARK[v.stage]} <strong>{STAGE_LABEL[v.stage]}</strong>
          {v.is_open ? `｜${v.days}日続いている（赤 ${v.red_posts ?? 0}回・${mmdd(v.first_red_on)}〜）` : `｜${mmdd(v.first_red_on)}〜${mmdd(v.last_red_on)}・${v.closed_why === "green" ? "🟢が来て解消" : v.closed_why === "hand" ? "隊長が解消と書いた" : "赤が来なくなって解消"}（${mmdd(v.closed_on)}）`}
        </p>
        <p className="sub" style={{ margin: 0 }}>
          担当の隊長: {v.captain || "—"}・次に見る日: {v.nextLook ? mmdd(v.nextLook) : "—"}
          {v.nextLook && !v.nextByHand ? `（${v.overLine ? `${lineDays}日の線を越えた` : `${lineDays}日の線の日`}）` : ""}
          {st.data?.note ? `・メモ: ${st.data.note}` : ""}
        </p>
        <p className="meta" style={{ margin: "6px 0 0" }}>
          ID {v.id}（段階を変える: <code>python3 scripts/jarvis_red_streaks.py set --id {v.id} --stage owner --next YYYY-MM-DD --by ラス隊長</code>）
        </p>
      </section>

      <h2>赤の履歴（日付ごと）</h2>
      {events.length === 0 ? <p className="empty">記録がありません。</p> : null}
      <ul style={{ listStyle: "none", padding: 0 }}>
        {[...byDay.entries()].map(([day, list]) => (
          <li key={day} className="card" style={{ padding: "8px 14px", marginBottom: 8 }}>
            <strong>
              {mmdd(day)} {list.map((e) => COLOR_MARK[e.color]).join("")}
            </strong>
            <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {list.map((e) => (
                <li key={e.ts} style={{ margin: "4px 0", overflowWrap: "anywhere" }}>
                  {COLOR_MARK[e.color]} {e.line || "（中身なし）"}
                  <span className="meta">
                    {" "}
                    — {e.posted_at ? formatJstMmDdHm(e.posted_at) : ""} {CHANNEL_LABEL[e.channel || ""] || ""} {e.poster || ""}
                    {e.permalink ? (
                      <>
                        {" "}
                        <a href={e.permalink} target="_blank" rel="noreferrer">
                          投稿 →
                        </a>
                      </>
                    ) : null}
                  </span>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>

      <h2>スレッドで手を打った記録</h2>
      {actions.length === 0 ? <p className="empty">赤の投稿のスレッドに返信はありません。</p> : null}
      {actions.map((e) => (
        <section key={e.ts} className="card" style={{ padding: "8px 14px", marginBottom: 8 }}>
          <p className="meta" style={{ margin: 0 }}>
            {mmdd(e.day)} の赤への返信（{e.replies?.length}件）
            {e.permalink ? (
              <>
                {" "}
                <a href={e.permalink} target="_blank" rel="noreferrer">
                  スレッド →
                </a>
              </>
            ) : null}
          </p>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {(e.replies || []).map((r, i) => (
              <li key={r.ts || i} style={{ margin: "4px 0", overflowWrap: "anywhere" }}>
                <strong>{r.who || "—"}</strong>: {r.text}
              </li>
            ))}
          </ul>
        </section>
      ))}

      <h2>段階の変更の履歴</h2>
      {logs.length === 0 ? (
        <p className="empty">まだ人の変更はありません（既定は「ラス隊長が対応中」）。</p>
      ) : (
        <ul>
          {logs.map((l) => (
            <li key={l.created_at}>
              {formatJstMmDdHm(l.created_at)} {l.by_name || "—"}: {l.stage ? `${STAGE_MARK[l.stage]} ${STAGE_LABEL[l.stage]}` : "段階そのまま"}
              {l.next_look_on ? `・次に見る日 ${mmdd(l.next_look_on)}` : ""}
              {l.note ? `・${l.note}` : ""}
            </li>
          ))}
        </ul>
      )}
    </Shell>
  );
}

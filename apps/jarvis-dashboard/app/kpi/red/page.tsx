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
  sortViews,
  viewSignal,
  type RedSignalRow,
  type RedView,
  type StageRow,
} from "@/lib/redStreaks";

export const dynamic = "force-dynamic";
export const metadata = { title: "続いている赤｜Jarvis" };

async function load() {
  const sb = createServiceClient();
  if (!sb) return null;
  const [sig, st, meta] = await Promise.all([
    sb.from("red_signals").select("*").limit(500),
    sb.from("red_signal_stage").select("signal_id,stage,next_look_on,updated_by,note,updated_at").limit(500),
    sb.from("sync_meta").select("key,value").in("key", ["red_streak_settings", "red_streak_meta"]),
  ]);
  const m = new Map((meta.data || []).map((r) => [r.key as string, r.value as string | null]));
  let collected: { generated_at?: string; errors?: string[] } = {};
  try {
    collected = JSON.parse(m.get("red_streak_meta") || "{}");
  } catch {
    collected = {};
  }
  return {
    error: sig.error?.message || st.error?.message || null,
    signals: (sig.data || []) as RedSignalRow[],
    stages: new Map(((st.data || []) as StageRow[]).map((s) => [s.signal_id, s])),
    lineDays: parseLineDays(m.get("red_streak_settings")),
    collected,
  };
}

// スマホではカードに並べ替える（display を変えると表の role が消えるので、role を書いて残す）。
// カード内の見出し（kr-label）は目で読む用。読み上げは列見出し（スマホでも隠すだけで残る）が受け持つ。
function Label({ children }: { children: string }) {
  return (
    <span className="kr-label" aria-hidden="true">
      {children}
    </span>
  );
}

function Row({ v }: { v: RedView }) {
  return (
    <tr role="row" className={v.overLine ? "red-over" : undefined}>
      <td role="cell" className="kr-title">
        <a href={`/kpi/red/${v.id}`}>
          <strong>{v.title}</strong>
        </a>
      </td>
      <td role="cell" className="kr-captain">
        <Label>担当</Label>
        {v.captain || "—"}
      </td>
      <td role="cell" className="kr-first">
        <Label>初めて赤</Label>
        {mmdd(v.first_red_on)}
      </td>
      <td role="cell" className="kr-days">
        <strong>{v.days}日</strong>
        <span className="kr-sub">
          （{v.red_posts ?? 0}回）{v.overLine ? " ⚠" : ""}
        </span>
      </td>
      <td role="cell" className="kr-latest">
        {v.latest_line || "—"}
      </td>
      <td role="cell" className="kr-stage">
        {STAGE_MARK[v.stage]} {STAGE_LABEL[v.stage]}
        {!v.stageByHand && v.stage === "rasu" ? <span className="meta">（既定）</span> : null}
      </td>
      <td role="cell" className={v.nextLook ? "kr-next" : "kr-next is-empty"}>
        <Label>次に見る日</Label>
        {v.nextLook ? mmdd(v.nextLook) : "—"}
        {v.nextLook && !v.nextByHand ? <span className="meta kr-sub">（{v.overLine ? "線越え・今日" : "線の日"}）</span> : null}
      </td>
      <td role="cell" className={v.latest_permalink ? "kr-link" : "kr-link is-empty"}>
        {v.latest_permalink ? (
          <a href={v.latest_permalink} target="_blank" rel="noreferrer">
            {CHANNEL_LABEL[v.latest_channel || ""] || "Slack"} →
          </a>
        ) : (
          "—"
        )}
      </td>
    </tr>
  );
}

const HEADS = ["信号", "担当の隊長", "初めて赤", "続いた日数（回数）", "最新の赤の中身", "段階", "次に見る日", "元の投稿"];

function Table({ rows, compact }: { rows: RedView[]; compact?: boolean }) {
  return (
    <div className="kpi-red-wrap">
      <table role="table" className={`prop-event-table kpi-red-table${compact ? " is-compact" : ""}`}>
        <thead role="rowgroup">
          <tr role="row">
            {HEADS.map((h) => (
              <th key={h} role="columnheader" scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody role="rowgroup">
          {rows.map((v) => (
            <Row key={v.id} v={v} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default async function RedStreaksPage() {
  const d = await load();
  if (!d) {
    return (
      <Shell active="/kpi">
        <h1>続いている赤</h1>
        <p className="empty">Supabase が未設定のため読めません。</p>
      </Shell>
    );
  }
  const today = jstToday(Date.now());
  const views = sortViews(d.signals.map((r) => viewSignal(r, d.stages.get(r.id), today, d.lineDays)));
  const open = views.filter((v) => v.is_open);
  const closed = views.filter((v) => !v.is_open);
  const over = open.filter((v) => v.overLine);
  const owner = open.filter((v) => v.stage === "owner");

  return (
    <Shell active="/kpi">
      <p className="meta">
        <a href="/kpi?b=stuck">← KPI（止まっている物）へ戻る</a>
      </p>
      <h1>続いている赤</h1>
      <p className="sub">
        Slack（#ops・#consult・#report・#ai-hub）の 🔴 を信号ごとにまとめ、何日続いているかを出しています（AI は使いません）。
        赤はまずラス隊長が一次対応し、{d.lineDays}日を越えて続く物を松野さんが見ます。
      </p>
      {d.error ? <p className="empty">読み込みに失敗: {d.error}</p> : null}

      <section className="card" style={{ padding: "12px 14px", margin: "12px 0", display: "flex", flexWrap: "wrap", gap: "6px 20px" }}>
        <span style={{ fontSize: 15 }}>
          <strong style={{ fontSize: 20 }}>🔴 {open.length}</strong> 今赤
        </span>
        <span style={{ fontSize: 15 }}>
          <strong style={{ fontSize: 20 }}>⚠ {over.length}</strong> {d.lineDays}日越え
        </span>
        <span style={{ fontSize: 15 }}>
          <strong style={{ fontSize: 20 }}>🙏 {owner.length}</strong> 松野さんの判断待ち
        </span>
        <span className="sub" style={{ fontSize: 13, width: "100%" }}>
          最後に集めた時刻 {d.collected.generated_at ? formatJstMmDdHm(d.collected.generated_at) : "—"}
          {d.collected.errors?.length ? `・読めなかった元 ${d.collected.errors.length}件` : ""}
        </span>
      </section>

      {open.length ? <Table rows={open} /> : <p className="empty">今赤の信号はありません。</p>}

      {closed.length ? (
        <details className="card" style={{ padding: "4px 14px", marginBottom: 12 }}>
          <summary style={{ cursor: "pointer", padding: "10px 0", minHeight: 44 }}>✅ 解消した赤（{closed.length}件）</summary>
          <Table rows={closed} compact />
        </details>
      ) : null}

      <details className="card" style={{ padding: "4px 14px" }}>
        <summary style={{ cursor: "pointer", padding: "10px 0", minHeight: 44 }}>数え方と段階の変え方</summary>
        <p>
          続いた日数＝初めて赤の日から今日まで（暦日）。回数＝その間の赤の投稿の数。🟢の投稿が来たら続きは終わり（🟡では終わらない）、8日赤が来なければ解消。直っても🟢を投稿しない 516 業者開拓（S2・S9）は、元の見張りが正常で、最後の赤より後の日に送信があれば解消。最後の赤より後の日に段階を resolved（解消）と書いた物も、その時点で解消（また赤が来れば開き直す）。
          同じ信号は見出し（札・日付・件数を外した物）と社員番号でまとめています。
        </p>
        <p>
          段階と次に見る日は、ラス隊長・大佐が <code>python3 scripts/jarvis_red_streaks.py set --id &lt;ID&gt; --stage owner --next 2026-12-22 --by ラス隊長</code> で書きます
          （段階: rasu＝ラス隊長が対応中／owner＝松野さんの判断待ち／yellow＝黄に下げた／resolved＝解消）。
          線の日数は <code>… line --days 4 --by 大佐</code>。
        </p>
        <p className="meta">データ元: Supabase red_signals・red_signal_stage（収集は GitHub Actions red-streaks.yml・1日3回）</p>
      </details>
    </Shell>
  );
}

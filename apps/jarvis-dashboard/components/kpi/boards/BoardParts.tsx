/**
 * KPI ボードの共通の部品（アイテム592）。状態の色は 4つ（赤・黄・緑・灰）、量は青だけ。
 * 色だけで伝えない: 状態は必ず字（要対応・注意・良好・未定）を添える。
 */
import type { KpiSignal } from "@/lib/kpi";
import RowButtons from "./RowButtons";
import { OWNER_NAME, RED_LIST_HREF, type Ban, type Due, type ScopeCheck, type TileGroup, type TurnItem } from "@/lib/kpiBoards";

export const SIG_TEXT: Record<KpiSignal, string> = { red: "要対応", yellow: "注意", green: "良好", none: "未定" };

/** 状態の印（丸＋字） */
export function StatusDot({ sig, label }: { sig: KpiSignal; label?: boolean }) {
  return (
    <span className={`kb-status sig-${sig}`}>
      <span className="kb-dot" aria-hidden="true" />
      {label === false ? <span className="kb-sr">{SIG_TEXT[sig]}</span> : SIG_TEXT[sig]}
    </span>
  );
}

/** 担当の札（松野さんの番は濃く、担当は薄く） */
export function WhoTag({ who }: { who: string }) {
  return <span className={`kb-tag kb-who${who === OWNER_NAME ? " is-owner" : ""}`}>{who}</span>;
}

/** 期日の札（過ぎた物は赤） */
export function DueTag({ due }: { due: Due | null }) {
  if (!due) return <span className="kb-tag kb-due is-none">期日なし</span>;
  return <span className={`kb-tag kb-due${due.over ? " is-over" : ""}`}>{due.text}</span>;
}

/** 推移の小さな線（量＝青。目標は点線）。点が2つ未満なら出さない */
function BanSpark({ values, goal }: { values: (number | null)[]; goal: number | null }) {
  const pts = values.map((v, i) => (v != null && Number.isFinite(v) ? { v, i } : null)).filter((p): p is { v: number; i: number } => p != null);
  if (pts.length < 2) return <span className="kb-ban-spark is-empty" aria-hidden="true" />;
  const W = 220;
  const H = 40;
  const all = [...pts.map((p) => p.v), ...(goal != null ? [goal] : [])];
  const min = Math.min(...all);
  const max = Math.max(...all);
  const span = max - min || 1;
  const x = (i: number) => (values.length > 1 ? (i / (values.length - 1)) * (W - 8) + 4 : W / 2);
  const y = (v: number) => H - 5 - ((v - min) / span) * (H - 10);
  const last = pts[pts.length - 1];
  return (
    <svg className="kb-ban-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={`推移 ${pts.length}点`}>
      {goal != null ? <line className="kb-spark-goal" x1="0" x2={W} y1={y(goal)} y2={y(goal)} /> : null}
      <polyline className="kb-spark-line" points={pts.map((p) => `${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ")} />
      <circle className="kb-spark-last" cx={x(last.i)} cy={y(last.v)} r="3" />
    </svg>
  );
}

/** 上段の大きな数字（1枚3つまで） */
export function BigNumber({ ban }: { ban: Ban }) {
  const body = (
    <>
      <span className="kb-ban-label">
        <StatusDot sig={ban.sig} />
        <span className="kb-ban-name">{ban.label}</span>
      </span>
      <span className="kb-ban-value">
        {ban.value}
        {ban.unit ? <small>{ban.unit}</small> : null}
      </span>
      <BanSpark values={ban.spark} goal={ban.goal} />
      <span className="kb-ban-note">{ban.note ?? "\u00a0"}</span>
    </>
  );
  return ban.href ? (
    <a className={`kb-ban sig-${ban.sig}`} href={ban.href}>
      {body}
    </a>
  ) : (
    <div className={`kb-ban sig-${ban.sig}`}>{body}</div>
  );
}

/** 一覧の1行（状態・題・何をするか・値・担当の札・期日の札・開く先）。buttons が true の行は下にボタン3つ */
export function TurnRow({ item, buttons }: { item: TurnItem; buttons?: boolean }) {
  const mark = item.mark;
  const body = (
    <>
      <StatusDot sig={item.sig} />
      <span className="kb-row-main">
        <span className="kb-row-title">{item.title}</span>
        <span className="kb-row-detail">{item.detail}</span>
      </span>
      <span className="kb-row-value">{item.value ?? ""}</span>
      <WhoTag who={item.who} />
      {mark ? <span className={`kb-tag kb-mark is-${mark.kind}`}>{mark.text}</span> : <DueTag due={item.due} />}
      <span className={`kb-row-act${item.action ? "" : " is-none"}`}>{item.action ? `${item.action} →` : ""}</span>
    </>
  );
  // 押せるのは松野さんの番の行だけ。済みにした行にはもう出さない（渡せなかった行は押し直せる）
  const canPress = buttons && item.turn === "owner" && mark?.kind !== "done";
  const cls = `kb-row sig-${item.sig}${mark ? ` has-mark is-${mark.kind}` : ""}`;
  const row = item.href ? (
    <a className={cls} href={item.href} data-kb-row data-kb-act={item.action ?? "開く"} {...(canPress ? {} : { "data-kb-item": "" })}>
      {body}
    </a>
  ) : (
    <div className={cls} tabIndex={0} data-kb-row {...(canPress ? {} : { "data-kb-item": "" })}>
      {body}
    </div>
  );
  if (!canPress) return row;
  return (
    <div className="kb-rowwrap" data-kb-item="">
      {row}
      <RowButtons rowId={item.id} title={item.title} value={item.value} href={item.href} />
    </div>
  );
}

/** 状態ごとの数の帯（赤・黄・緑・灰）。数は字でも書く */
export function SigBar({ counts }: { counts: Record<KpiSignal, number> }) {
  const order: KpiSignal[] = ["red", "yellow", "green", "none"];
  const total = order.reduce((a, k) => a + counts[k], 0);
  if (!total) return null;
  return (
    <div className="kb-sigbar">
      <div className="kb-sigbar-bar" aria-hidden="true">
        {order.map((k) => (counts[k] ? <span key={k} className={`sig-${k}`} style={{ flexGrow: counts[k] }} /> : null))}
      </div>
      <div className="kb-sigbar-legend">
        {order.map((k) => (
          <span key={k} className={`kb-status sig-${k}`}>
            <span className="kb-dot" aria-hidden="true" />
            {SIG_TEXT[k]} {counts[k]}
          </span>
        ))}
      </div>
    </div>
  );
}

/** 全部の数字の小さな札（枚ごと）。色の帯＝状態。押すとその数字の詳しい所へ */
export function TileGroups({ groups }: { groups: TileGroup[] }) {
  return (
    <>
      {groups.map((g) => (
        <div key={g.id} className="kb-tiles-group">
          <h3>
            <a href={g.href}>{g.label}</a>
          </h3>
          <div className="kb-tiles">
            {g.tiles.map((t) => (
              <a key={t.id} className={`kb-tile sig-${t.sig}`} href={t.href} title={`${t.name}（${SIG_TEXT[t.sig]}）`}>
                <span className="kb-tile-name">{t.name}</span>
                <span className="kb-tile-value">
                  {t.value}
                  <span className="kb-sr">（{SIG_TEXT[t.sig]}）</span>
                </span>
              </a>
            ))}
          </div>
        </div>
      ))}
    </>
  );
}

/** 集計範囲の照合: 「自分の対応」と「全部の数字の赤」が同じ物を数えているか。違う時は差の理由を出す（同じ読み込み・同じ時点） */
export function ScopeNote({ check, updated }: { check: ScopeCheck; updated: string }) {
  return (
    <div className={`kb-scope${check.same ? " is-same" : ""}`} role="note" aria-label="集計範囲の照合">
      <strong>{check.same ? "そろっている" : "数が違う理由"}</strong>
      <span className="kb-scope-lines">
        {check.lines.map((l) => (
          <span key={l}>{l}</span>
        ))}
        <span className="kb-scope-time">
          どちらも同じ読み込み（{updated}）の数字。<a href={RED_LIST_HREF}>赤の数字の一覧を開く →</a>
        </span>
      </span>
    </div>
  );
}

/**
 * /kpi の1枚目の上段: 主要 KPI の札（実績・期待値・差・値の日付・「要」の印）と、要対応を絞る小さな札（アイテム592）。
 * 札はリンク（?k=…）。押すと下の要対応がその KPI に紐付く行だけになる。もう一度押すか「すべて」で戻る。
 * 中身は lib/kpiPrimary.ts の純関数が作る。ここは出すだけ。
 */
import { BOARDS } from "@/lib/kpiBoards";
import { NO_GOAL, UNLINKED, kpiHref, type OtherChip, type PrimaryTile } from "@/lib/kpiPrimary";
import { StatusDot } from "./BoardParts";

const boardLabel = (id: string) => BOARDS.find((b) => b.id === id)?.label ?? "";

function countText(mine: number, tantou: number): string {
  if (!mine && !tantou) return "要対応なし";
  return [mine ? `松野さんの番 ${mine}` : "", tantou ? `担当 ${tantou}` : ""].filter(Boolean).join("・");
}

export default function PrimaryKpis({
  tiles,
  others,
  selected,
  keep,
  total,
}: {
  tiles: PrimaryTile[];
  others: OtherChip[];
  selected: string | null;
  /** 札のリンクに残す URL の値（audit など） */
  keep: Record<string, string | undefined>;
  /** 要対応の行の全部の数（すべて の札に出す） */
  total: number;
}) {
  const need = tiles.filter((t) => t.need).length;
  return (
    <section className="kp" aria-label="主要な KPI">
      <h2 className="kp-head">
        主要な KPI
        <small>
          {tiles.length}個・期待値から外れている「要」{need}個。札を押すと、下の要対応をその KPI の物だけにする
        </small>
      </h2>
      <div className="kp-grid">
        {tiles.map((t) => {
          const on = selected === t.id;
          return (
            <a
              key={t.id}
              className={`kp-tile sig-${t.sig}${on ? " is-on" : ""}${t.need ? " is-need" : ""}${t.missing ? " is-missing" : ""}`}
              href={kpiHref(t.id, selected, keep)}
              aria-pressed={on}
              data-kb-label={on ? `「${t.label}」の絞り込みを外す` : `要対応を「${t.label}」で絞る`}>
              <span className="kp-top">
                <span className="kp-board">{boardLabel(t.board)}</span>
                {t.need ? <span className="kp-need" title="期待値から外れている">要</span> : null}
              </span>
              <span className="kp-label">{t.label}</span>
              <span className="kp-value">
                {t.value}
                {t.unit ? <small>{t.unit}</small> : null}
              </span>
              <span className="kp-lines">
                <span className="kp-line">
                  <span className="kp-k">期待値</span>
                  {t.goal != null ? <b>{t.goal}</b> : <b className="kp-nogoal">{NO_GOAL}</b>}
                </span>
                <span className="kp-line">
                  <span className="kp-k">差</span>
                  <b className={t.off ? "kp-off" : ""}>{t.gap ?? "—"}</b>
                </span>
                <span className="kp-line kp-asof">
                  <span className="kp-k">値の日付</span>
                  {t.asOf ?? "時刻なし"}
                </span>
              </span>
              <span className={`kp-count${t.mine ? " has" : ""}`}>
                <StatusDot sig={t.sig} label={false} />
                {countText(t.mine, t.tantou)}
              </span>
            </a>
          );
        })}
      </div>
      <nav className="kp-chips" aria-label="要対応を KPI で絞る">
        <a className={`kp-chip${selected ? "" : " is-on"}`} href={kpiHref(null, selected, keep)} aria-pressed={!selected} data-kb-label="要対応をすべて出す">
          すべて <b>{total}</b>
        </a>
        {others.length ? <span className="kp-chips-k">ほかの KPI・紐付けなし:</span> : null}
        {others.map((o) => (
          <a
            key={o.id}
            className={`kp-chip${selected === o.id ? " is-on" : ""}${o.id === UNLINKED ? " is-unlinked" : ""}`}
            href={kpiHref(o.id, selected, keep)}
            aria-pressed={selected === o.id}
            data-kb-label={`要対応を「${o.label}」で絞る`}>
            {o.label} <b>{o.mine + o.tantou}</b>
          </a>
        ))}
      </nav>
    </section>
  );
}

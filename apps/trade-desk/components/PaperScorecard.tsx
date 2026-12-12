import styles from "./PaperScorecard.module.css";
import {
  LIGHT_ICON,
  headline,
  beforeLine,
  type Scorecard,
} from "@/lib/paperScorecard";

/** /paper の「成績表」。縦に1項目ずつ（iPhone で読める）。計算は lib/paperScorecard.ts。 */
export default function PaperScorecard({
  card,
  error,
}: {
  card: Scorecard | null;
  error?: string | null;
}) {
  if (!card) {
    return (
      <section aria-label="成績表" style={{ marginBottom: 24 }}>
        <h2 style={{ fontSize: "1.05rem" }}>成績表</h2>
        <div className="card">
          <p className={`meta ${styles.error}`}>
            成績表を読めませんでした{error ? `（${error}）` : ""}。
          </p>
        </div>
      </section>
    );
  }
  return (
    <section aria-label="成績表" style={{ marginBottom: 24 }}>
      <h2 style={{ fontSize: "1.05rem" }}>成績表</h2>
      <p className={styles.head}>{headline(card)}</p>
      <p className={styles.period}>
        期間 {card.from ?? "—"} 〜 {card.to}（{card.weeks == null ? "—" : card.weeks.toFixed(1)}週）・
        実発注なしの仮想の売買。⚪は未集計（不合格ではない）。
      </p>
      <ul className={styles.list}>
        {card.metrics.map((m) => (
          <li key={m.key} className={styles.item}>
            <span className={styles.light} aria-label={m.light}>
              {LIGHT_ICON[m.light]}
            </span>
            <span className={styles.title}>{m.title}</span>
            <span className={styles.value}>{m.value}</span>
            <span className={styles.note}>{m.note}</span>
            <span className={styles.rule}>合格線: {m.rule}</span>
          </li>
        ))}
      </ul>
      {card.before ? (
        <p className={styles.period} style={{ marginTop: 12 }}>
          参考（試行の前）: {beforeLine(card.before)}
        </p>
      ) : null}
    </section>
  );
}

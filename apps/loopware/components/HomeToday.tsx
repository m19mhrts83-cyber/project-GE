"use client";

import Link from "next/link";
import { useHubCounts } from "./HubBadges";
import { etaMinutes, type TodayBead } from "@/lib/homeToday";

/**
 * ホームの一番上（スマホだけ・2026-12-05 試作）。今日の残り・判断をはじめる・列ごとの残り・今日の判断の粒。
 * 読めなかった数字・粒は出さない。所要の目安は判断デスクの実測（表示→判断）があるときだけ。
 */

const BEAD_LABEL: Record<TodayBead, string> = { take: "採る", reply: "返信", skip: "見送る", hold: "迷う" };
const BEAD_ORDER: TodayBead[] = ["take", "reply", "skip", "hold"];

type Row = { key: string; label: string; n: number; href: string; tone: "reply" | "hold" | "take" };

export default function HomeToday() {
  const { ready, c } = useHubCounts();
  if (!ready) {
    return (
      <section className="home-today" aria-busy="true">
        <span className="sk sk-meta" />
        <span className="sk sk-title" />
        <span className="sk home-cta-sk" />
      </section>
    );
  }

  const desk = typeof c.desk === "number" ? c.desk : null;
  const left = typeof c.left === "number" ? c.left : null;
  const drafts = typeof c.drafts === "number" ? c.drafts : null;

  // 残り・次の一手（迷ったもの）は判断デスクの内数。行では分けて、合計では二重に数えない
  const rows: Row[] = [];
  if (desk !== null) {
    const fresh = Math.max(0, desk - (left ?? 0));
    if (fresh > 0) rows.push({ key: "desk", label: "メールの判断", n: fresh, href: "/desk?surface=triage", tone: "reply" });
  }
  if (left !== null && left > 0) rows.push({ key: "left", label: "迷ったもの（見直し）", n: left, href: "/desk?surface=triage&view=left", tone: "hold" });
  if (drafts !== null && drafts > 0) rows.push({ key: "drafts", label: "下書きの確認", n: drafts, href: "/drafts", tone: "take" });

  const known = desk !== null || drafts !== null;
  const total = (desk ?? 0) + (drafts ?? 0);
  const capped = Boolean(c.deskCapped);
  const eta = capped ? null : etaMinutes(desk, c.decideMedianMs);
  const beads = Array.isArray(c.todayBeads) ? c.todayBeads : null;
  const used = beads ? BEAD_ORDER.filter((b) => beads.includes(b)) : [];

  return (
    <section className="home-today" aria-label="今日の残り">
      {known ? (
        <div className="home-head">
          <span className="home-eyebrow">今日の残り</span>
          <h1 className="home-left">
            あと {total}
            {capped ? "+" : ""} 件
            {eta !== null ? <span className="home-eta">{drafts ? "メール" : ""}約 {eta} 分</span> : null}
          </h1>
        </div>
      ) : null}

      <Link className="home-cta" href="/desk?surface=triage">判断をはじめる</Link>

      {rows.length ? (
        <ul className="home-rows">
          {rows.map((r) => (
            <li key={r.key}>
              <Link href={r.href}>
                <span className={`home-dot t-${r.tone}`} aria-hidden="true" />
                <span className="home-row-label">{r.label}</span>
                <b>{r.n}</b>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}

      {beads && beads.length ? (
        <div className="home-beads">
          <span className="home-eyebrow">今日の判断 {beads.length} 件</span>
          <div className="home-bead-row" role="img" aria-label={used.map((b) => `${BEAD_LABEL[b]} ${beads.filter((x) => x === b).length}件`).join("・")}>
            {beads.map((b, i) => (
              <i key={i} className={`home-bead b-${b}`} />
            ))}
          </div>
          <span className="home-legend">
            {used.map((b) => (
              <span key={b}>
                <i className={`home-bead b-${b}`} aria-hidden="true" />
                {BEAD_LABEL[b]}
              </span>
            ))}
          </span>
        </div>
      ) : null}
    </section>
  );
}

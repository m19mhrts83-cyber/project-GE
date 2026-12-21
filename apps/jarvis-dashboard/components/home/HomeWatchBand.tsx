import {
  LEVEL_LABEL,
  HomeLevel,
  watchSortKey,
} from "@/lib/homeLevels";
import { isOpsEphemeralId, opsWatchVisibleOnHome } from "@/lib/opsWatch";
import {
  buildWatchAckFingerprint,
  isWatchAckActive,
} from "@/lib/watchUserAck";
import { humanizeWatchSummary } from "@/lib/homeText";
import { zaimWatchVisibleOnHome } from "@/lib/zaimWatchPin";
import { createClient } from "@/lib/supabase/server";
import { watchHref } from "./homeHelpers";

function displayHints(
  pl: Record<string, unknown>
): Record<string, unknown> {
  const dh = pl.display_hints;
  return dh && typeof dh === "object"
    ? (dh as Record<string, unknown>)
    : {};
}

/** display_hints.suppress_home（quiet_until 前）ならホームから外す */
function isDisplayHintSuppressed(pl: Record<string, unknown>): boolean {
  const dh = displayHints(pl);
  if (dh.suppress_home !== true) return false;
  const until = String(dh.quiet_until || "");
  if (!until) return true;
  const t = Date.parse(until);
  if (Number.isNaN(t)) return true;
  return Date.now() < t;
}

function effectiveLevel(
  level: string | null | undefined,
  pl: Record<string, unknown>
): HomeLevel {
  const dh = displayHints(pl);
  if (dh.demote === true) return "info";
  const lv = String(level || "info");
  if (lv === "attention" || lv === "warn" || lv === "info") return lv;
  return "info";
}

export default async function HomeWatchBand() {
  const supabase = await createClient();
  const { data: watchRows } = await supabase
    .from("watch_status")
    .select("*")
    .eq("status", "active");

  const watchNeed = (watchRows || [])
    .filter((w) => {
      const pl =
        w.payload && typeof w.payload === "object"
          ? (w.payload as Record<string, unknown>)
          : {};
      if (isDisplayHintSuppressed(pl)) return false;
      if (isOpsEphemeralId(String(w.id))) {
        return opsWatchVisibleOnHome(w);
      }
      const fp = buildWatchAckFingerprint({
        id: String(w.id),
        level: w.level,
        summary: w.summary,
        status: w.status,
        payload: pl,
      });
      // 汎用確認済はホーム要フォローから外す
      if (isWatchAckActive(pl, fp)) return false;
      if (w.id === "zaim_quality") {
        // ピンと同条件。確認待ち／直したよのあいだは残す
        if (zaimWatchVisibleOnHome(pl)) return true;
        return w.level !== "ok";
      }
      if (
        w.id === "etc_mileage" ||
        w.id === "vpoint" ||
        w.id === "rent_step" ||
        w.id === "cursor_pro_plus_downgrade" ||
        w.id === "mobile_plan" ||
        w.id === "card_debit_watch"
      ) {
        if (pl.show_banner === true) return true;
      }
      // 期限3日以内のみホーム（状況ウォッチ本体は従来どおり warn を残す）
      if (w.id === "glucon_report_due" || w.id === "quiet_edge_due") {
        return pl.show_banner === true;
      }
      return w.level !== "ok";
    })
    .sort((a, b) => {
      const pa =
        a.payload && typeof a.payload === "object"
          ? (a.payload as Record<string, unknown>)
          : {};
      const pb =
        b.payload && typeof b.payload === "object"
          ? (b.payload as Record<string, unknown>)
          : {};
      const dha = displayHints(pa);
      const dhb = displayHints(pb);
      const pinA =
        pa.pin_top === true ||
        pa.pin_home_top === true ||
        dha.pin_home_top === true ||
        a.id === "cursor_pro_plus_downgrade" ||
        a.id === "card_debit_watch";
      const pinB =
        pb.pin_top === true ||
        pb.pin_home_top === true ||
        dhb.pin_home_top === true ||
        b.id === "cursor_pro_plus_downgrade" ||
        b.id === "card_debit_watch";
      if (pinA !== pinB) return pinA ? -1 : 1;
      return (
        watchSortKey(effectiveLevel(a.level, pa)) -
          watchSortKey(effectiveLevel(b.level, pb)) ||
        String(b.updated_at || "").localeCompare(String(a.updated_at || ""))
      );
    });

  const counts = { attention: 0, warn: 0, info: 0 };
  for (const w of watchNeed) {
    const pl =
      w.payload && typeof w.payload === "object"
        ? (w.payload as Record<string, unknown>)
        : {};
    const lv = effectiveLevel(w.level, pl);
    if (lv in counts) counts[lv] += 1;
  }

  return (
      <div className="home-band home-band-watch">
        <div className="home-band-head">
          <h2 className="home-band-title">状況ウォッチ</h2>
          <p className="home-band-sub">仕組み・還元・同期などの健康診断</p>
        </div>

        <div className="stats home-stats">
          <div className="stat level-attention">
            要確認 <strong>{counts.attention}</strong>
          </div>
          <div className="stat level-warn">
            注意 <strong>{counts.warn}</strong>
          </div>
          <div className="stat level-info">
            参考 <strong>{counts.info}</strong>
          </div>
        </div>

        <section className="home-section">
          <div className="home-section-head">
            <h3>要フォロー</h3>
            <a href="/situation" className="home-more">
              すべて →
            </a>
          </div>
          {watchNeed.length === 0 ? (
            <p className="empty">
              いま要注意の項目はありません（ok のみ、または未 push）
            </p>
          ) : (
            <div className="watch-grid">
              {watchNeed.map((it) => {
                const pl =
                  it.payload && typeof it.payload === "object"
                    ? (it.payload as Record<string, unknown>)
                    : {};
                const level = effectiveLevel(it.level, pl);
                const { href, external } = watchHref(String(it.id), pl);
                const todoistUrl =
                  typeof pl.todoist_url === "string" && pl.todoist_url
                    ? pl.todoist_url
                    : null;
                return (
                  <div
                    key={it.id}
                    className={`card watch-card level-${level}`}
                  >
                    <a
                      href={href}
                      className="watch-card-main"
                      {...(external
                        ? { target: "_blank", rel: "noopener noreferrer" }
                        : {})}
                    >
                      <header>
                        <span className="lvl">{LEVEL_LABEL[level]}</span>
                        <strong title={it.title}>{it.title}</strong>
                      </header>
                      <p className="sum">{humanizeWatchSummary(it.summary)}</p>
                      {it.source ? <p className="meta">{it.source}</p> : null}
                    </a>
                    {todoistUrl ? (
                      <p className="watch-todoist">
                        <a
                          href={todoistUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          Todoist で開く →
                        </a>
                      </p>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>
  );
}

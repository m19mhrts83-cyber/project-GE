import {
  HomeLevel,
  mailPriorityToLevel,
  watchSortKey,
} from "@/lib/homeLevels";
import { isOpsEphemeralId, opsWatchVisibleOnHome } from "@/lib/opsWatch";
import {
  buildWatchAckFingerprint,
  isWatchAckActive,
} from "@/lib/watchUserAck";
import { zaimWatchVisibleOnHome } from "@/lib/zaimWatchPin";
import { isMailActionExcluded } from "@/lib/selfEmails";
import { createClient } from "@/lib/supabase/server";
import { wakeDueSnoozes } from "@/app/actions/triage";
import { deadlineLabel, todayJstYmd, urgentDeadline } from "@/lib/homeDeadline";
import { humanizeWatchSummary } from "@/lib/homeText";
import { watchHref } from "./homeHelpers";
import type { NowItem } from "./HomeNowCard";

export type TodayQueue = {
  /** 締切が迫ったものを先頭にした全件 */
  items: NowItem[];
  urgentCount: number;
  /** 取得の上限に当たり、実際はもっとある可能性 */
  capped: boolean;
  failed: boolean;
};

/** ホームの「今やること」の中身 */
export async function loadTodayQueue(): Promise<TodayQueue> {
  await wakeDueSnoozes();
  const supabase = await createClient();

  const [
    { data: watchRows, error: watchError },
    { data: mailRows, error: mailError },
  ] = await Promise.all([
    supabase.from("watch_status").select("*").eq("status", "active"),
    supabase
      .from("triage_items")
      .select(
        "id,lane,kind,status,partner,folder,subject,received_at,summary,priority,from_email,original_body",
      )
      .eq("status", "pending")
      .neq("kind", "activity")
      .order("received_at", { ascending: false })
      .limit(40),
  ]);

  const watchNeed = (watchRows || [])
    .filter((w) => {
      if (isOpsEphemeralId(String(w.id))) {
        return opsWatchVisibleOnHome(w);
      }
      const pl =
        w.payload && typeof w.payload === "object"
          ? (w.payload as Record<string, unknown>)
          : {};
      const fp = buildWatchAckFingerprint({
        id: String(w.id),
        level: w.level,
        summary: w.summary,
        status: w.status,
        payload: pl,
      });
      if (isWatchAckActive(pl, fp)) return false;
      if (w.id === "zaim_quality") {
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
      const pinA =
        pa.pin_top === true ||
        pa.pin_home_top === true ||
        a.id === "cursor_pro_plus_downgrade" ||
        a.id === "card_debit_watch";
      const pinB =
        pb.pin_top === true ||
        pb.pin_home_top === true ||
        b.id === "cursor_pro_plus_downgrade" ||
        b.id === "card_debit_watch";
      if (pinA !== pinB) return pinA ? -1 : 1;
      return (
        watchSortKey(a.level) - watchSortKey(b.level) ||
        String(b.updated_at || "").localeCompare(String(a.updated_at || ""))
      );
    });

  const mails = (mailRows || [])
    .filter(
      (m) =>
        !isMailActionExcluded({
          fromEmail: m.from_email,
          body: m.original_body,
        }),
    )
    .slice()
    .sort((a, b) => {
      const la = mailPriorityToLevel(a.priority);
      const lb = mailPriorityToLevel(b.priority);
      const order = { attention: 0, warn: 1, info: 2 } as const;
      return order[la] - order[lb];
    });
  const partnerMails = mails.filter((m) => m.lane === "partner");
  const attentionWatch = watchNeed.filter(
    (w) =>
      w.level === "attention" ||
      w.level === "warn" ||
      w.id === "card_debit_watch"
  );

  const today = todayJstYmd();
  const mailItems: NowItem[] = partnerMails.map((m) => ({
    key: `mail-${m.id}`,
    href: `/mail/${encodeURIComponent(m.id)}`,
    level: mailPriorityToLevel(m.priority),
    title: m.partner || m.from_email || "パートナー",
    detail: m.subject || "（件名なし）",
    reason: "パートナーからの未対応の連絡です",
  }));
  const watchItems = attentionWatch.map((w) => {
    const level = (
      ["attention", "warn", "info"].includes(w.level) ? w.level : "info"
    ) as HomeLevel;
    const { href, external } = watchHref(String(w.id));
    const deadline = urgentDeadline(w.payload, today);
    const item: NowItem = {
      key: `watch-${w.id}`,
      href,
      external,
      level,
      title: w.title || String(w.id),
      detail: humanizeWatchSummary(w.summary).replace(/\s+/g, " ").trim().slice(0, 80),
      reason: deadline ? deadlineLabel(deadline) : "状況ウォッチで確認が必要です",
      urgent: Boolean(deadline),
    };
    return { item, daysLeft: deadline?.daysLeft };
  });
  const urgent = watchItems
    .filter((w) => w.daysLeft !== undefined)
    .sort((a, b) => a.daysLeft! - b.daysLeft!)
    .map((w) => w.item);

  return {
    items: [
      ...urgent,
      ...mailItems,
      ...watchItems.filter((w) => w.daysLeft === undefined).map((w) => w.item),
    ],
    urgentCount: urgent.length,
    capped: (mailRows || []).length >= 40,
    failed: Boolean(watchError || mailError),
  };
}

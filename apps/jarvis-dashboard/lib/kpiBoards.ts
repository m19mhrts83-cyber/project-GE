/**
 * KPI ボード（/kpi・アイテム592・2026-12-23 松野さん決定）— 枚の並び・どの数字がどの枚か・
 * 「松野さんの番」の決め方をまとめる純関数。読むだけ。値は lib/kpiLoad.ts が集めた物をそのまま使う。
 *
 * 決まり:
 * - 入口は「要対応」（松野さんの番の一覧）。続けてテーマの枚 4つ。
 * - タブの数字は全部「松野さんの番の数」。
 * - 状態の色は 4つ（赤・黄・緑・灰）。量は青だけ。上段の大きな数字は1枚3つまで。
 * - 元の無い数字は「元なし」と出す（0 と偽らない）。
 */
import { deltaLine, kpiSignal, SIGNAL_ORDER, type KpiCard, type KpiSignal } from "./kpi.ts";
import { valueBans, valueTurnItems, type ValueRow } from "./kpiValue.ts";
import type { RedView } from "./redStreaks.ts";

export type BoardId = "todo" | "judge" | "stuck" | "work" | "ai" | "estate" | "ask" | "tokens" | "value";
/** 赤・黄の行（松野さんの番・担当）を持つテーマの枚。要対応（全部の合計）と、番を数えない枚（大家業とお金・質問）は入らない */
export type ThemeBoardId = Exclude<BoardId, "todo" | "estate" | "ask" | "tokens">;
/** 松野さんの番を数えない枚（大きな数字だけの大家業とお金・台帳を見るだけの質問・数を見るだけのトークン） */
export const noTurnBoard = (id: BoardId): id is "estate" | "ask" | "tokens" => id === "estate" || id === "ask" || id === "tokens";

export type BoardDef = {
  id: BoardId;
  /** キー操作の数字（タブの並び順） */
  key: string;
  label: string;
  /** その枚が答える問い（見出しの下の小さな字） */
  ask: string;
};

export const BOARDS: BoardDef[] = [
  { id: "todo", key: "1", label: "要対応", ask: "今、松野さんの番は何か" },
  { id: "judge", key: "2", label: "判断", ask: "判断は溜まっていないか" },
  { id: "stuck", key: "3", label: "止まっている物", ask: "止まったまま気づかれていない物は無いか" },
  { id: "work", key: "4", label: "仕事の流れ", ask: "入る数より閉じる数が多いか" },
  { id: "ai", key: "5", label: "AI と育ち", ask: "枠を使い切れているか・チームは育っているか" },
  // 6 はキー盤（/kpi/keys）。大家業とお金は大きな数字だけの枚（2026-12-25 松野さん）。中身は lib/kpiEstate.ts
  { id: "estate", key: "7", label: "大家業とお金", ask: "物件は進んでいるか・手残りはいくらか" },
  // 質問の予約・照会台帳を見るだけの枚（アイテム642・2026-12-26 松野さん）。中身は lib/kpiAsk.ts
  { id: "ask", key: "8", label: "質問", ask: "AI は誰が何を聞いていて、次はいつか" },
  // AI のトークン消費を見るだけの枚（アイテム649・2026-12-26 松野さん了承の5者協議の案）。中身は lib/kpiTokens.ts
  { id: "tokens", key: "9", label: "トークン", ask: "同じ枠で、どの仕事にどれだけ使ったか" },
  // 6 routes to /kpi/keys in current navigation. Keep it and use the next digit.
  { id: "value", key: "0", label: "株・バリュー投資", ask: "記録と割安の物差しは、次の段へ進める状態か" },
];

export function boardOf(id: string | null | undefined): BoardDef {
  return BOARDS.find((b) => b.id === id) ?? BOARDS[0];
}

/** カード → 枚。ここに無いカードは月1の枚（毎日のボードには出さない） */
const CARD_BOARD: Record<string, ThemeBoardId> = {
  owner_wait: "judge",
  decision_review_due: "judge",
  decision_volume: "judge",
  decision_share: "judge",
  decision_capture: "judge",
  voice_pending: "judge",
  weekly_checkin: "judge",
  red_streaks: "stuck",
  schedule_health: "stuck",
  zaim_link: "stuck",
  backup_health: "stuck",
  stall: "stuck",
  line_text_rate: "stuck",
  speaker_unsure: "stuck",
  commute_brief: "stuck",
  daily_log: "stuck",
  partner_stall: "stuck",
  todoist_counts: "work",
  overdue_backlog: "work",
  flow: "work",
  project_progress: "work",
  ai_usage: "ai",
  agent_pace: "ai",
};

/** 月1で見る数字（大家業とお金・月1でしか動かない点数）。赤・黄の行（松野さんの番）には入れず「全部の数字」で見る。大家業とお金の大きな数字だけは 7 の枚にも出す */
export const MONTHLY_CARDS = ["landlord_cf", "buy_funnel", "portability", "uiux"];

export function cardBoard(cardId: string): ThemeBoardId | "monthly" {
  if (cardId.startsWith("value_")) return "value";
  if (cardId.startsWith("project_")) return "work";
  return CARD_BOARD[cardId] ?? "monthly";
}

/** 担当（松野さんの番でない赤・黄を持っている相手）。決まっていない物は起点の大佐 */
const CARD_WHO: Record<string, string> = {
  red_streaks: "ラス隊長",
};
export const OWNER_NAME = "松野さん";
export const DEFAULT_WHO = "大佐";

export type Turn = "owner" | "tantou";

export type Due = { text: string; over: boolean };

export type TurnItem = {
  id: string;
  board: ThemeBoardId;
  title: string;
  /** 何をすればよいか・何が起きているか（1行） */
  detail: string;
  /** 右に出す今の値（無ければ出さない） */
  value: string | null;
  sig: KpiSignal;
  turn: Turn;
  who: string;
  due: Due | null;
  href: string | null;
  /** 開く先の呼び名（「古い順に開く」など）。開く先が無ければ null */
  action: string | null;
  /** 押したボタンの効き（lib/kpiBoardActions.ts の applyActions が付ける） */
  mark?: { kind: string; text: string; opId?: string | null; item?: number | null };
};

/** 松野さんの番として数える行（「済み」にした行は、次の朝まで数えない） */
export const isMine = (i: TurnItem) => i.turn === "owner" && i.mark?.kind !== "done";

export type BoardExtra = {
  value?: ValueRow[] | null;
  /** orca.items＝線を越えた待ちのアイテムの番号（新しい写しから数えた時だけ入る。古い順） */
  wait?: { n: number; over3: number; oldest: number | null; orca?: { items?: { n: number; days: number }[] } | null } | undefined;
  red?: { views: RedView[]; ownerWait: number; lineDays: number } | undefined;
  /** Zaim の松野さん待ち（要判断・操作） */
  zaim?: { needsDecision: number; ownerActions: number; snapshotOld?: string | null } | undefined;
  /** AI に任せてよさそうな問いの種類（おすすめ通りに選ばれた率が高い物） */
  delegate?: { kinds: string[] } | undefined;
};

/** 任せる候補を出す数（行と表で同じ数にそろえる） */
export const DELEGATE_TOP = 5;

/** 待ちの線（日）。lib/kpiDecisionVolume.ts の WAIT_LIMIT_DAYS と同じ値 */
const WAIT_LINE = 3;

/** sig＝行の色を決まりで固定する時だけ入れる（無ければ元の数字の色から決める） */
type Mine = { title?: string; detail: string; value?: string; due: Due | null; action?: string; sig?: "red" | "yellow" };

/** カード1枚が松野さんの番か。番なら「何をするか」を返す（題は「何が起きているか」で書く） */
function ownerReason(c: KpiCard, extra: BoardExtra): Mine | null {
  if (c.id === "owner_wait") {
    const w = extra.wait;
    if (w && w.over3 > 0)
      return {
        title: `判断待ちが${WAIT_LINE}日を越えた`,
        detail: `今の待ち ${w.n}件のうち ${w.over3}件が線（${WAIT_LINE}日）の外。古い順に答える${waitItemsText(w.orca?.items)}`,
        value: `${w.over3}件`,
        due: { text: w.oldest != null ? `一番古い ${w.oldest}日` : `${WAIT_LINE}日超`, over: true },
        action: "古い順に開く",
        // 12/19 の決定: 判断待ちは 3日を越えたら黄。赤は締切が近い物だけ。待ちには締切の元がまだ無いので、赤にしない
        sig: "yellow",
      };
    return null;
  }
  if (c.id === "zaim_link" && c.needsOwner) {
    const z = extra.zaim;
    if (z)
      return {
        title: "Zaim に松野さんの操作待ちがある",
        detail: `要判断 ${z.needsDecision}件・操作 ${z.ownerActions}件（正常な口座 ${c.value}）${z.snapshotOld ? `。${z.snapshotOld}ので、今と違うことがある` : ""}`,
        value: `${z.needsDecision + z.ownerActions}件`,
        due: null,
        action: "Zaimの直し方を見る",
      };
  }
  // アイテム826: パートナーの用件が「本人の判断待ち」の時だけ松野さんの番。期限切れ・待ちが長い物は担当の番
  if (c.id === "partner_stall" && c.needsOwner)
    return { title: "パートナーの用件に松野さんの判断待ちがある", detail: c.needsOwner, due: null, action: "相手ごとに見る" };
  if (c.needsOwner) return { title: `${c.name}：松野さん待ち`, detail: c.needsOwner, due: null };
  if (c.id === "decision_review_due" && (c.num ?? 0) > 0)
    return { title: "見直し日を過ぎた判断がある", detail: `${c.num}件を見直す（続ける・改める・取り消す）`, due: { text: "見直し日を過ぎた", over: true } };
  if (c.id === "voice_pending" && (c.num ?? 0) > 0)
    return { title: "読み替えの確認が溜まっている", detail: `${c.num}件に そう／印だけ／違う を選んで、まとめて確定する`, due: null, action: "まとめて答える" };
  if (c.id === "weekly_checkin") {
    const s = kpiSignal(c);
    if (s === "red" || s === "yellow") return { title: "週1の1問にまだ答えていない", detail: "時間配分と宇宙の一歩に答える", due: { text: "今週", over: false } };
  }
  return null;
}

/**
 * 赤・黄の物を「松野さんの番」と「担当が持っている」に分けた一覧。
 * 続いている赤は、松野さんの判断待ちの信号を1件ずつ出す（残りはまとめて担当の1行）。
 * 月1の枚のカードは入れない。
 */
export function turnItems(cards: KpiCard[], extra: BoardExtra = {}): TurnItem[] {
  const out: TurnItem[] = valueTurnItems(extra.value ?? null);
  for (const c of cards) {
    const board = cardBoard(c.id);
    if (board === "monthly" || board === "value") continue;
    const sig = kpiSignal(c);
    const base = { board, value: sig === "none" && c.num == null ? null : c.value, href: c.href ?? null, action: c.href ? "開く" : null };
    if (c.id === "red_streaks") {
      const mine = (extra.red?.views ?? []).filter((v) => v.is_open && v.stage === "owner");
      for (const v of mine)
        out.push({
          ...base,
          id: `red:${v.id}`,
          title: v.title,
          detail: `赤が ${v.days}日続いている。松野さんの判断待ち`,
          value: `${v.days}日`,
          sig: "red",
          turn: "owner",
          who: OWNER_NAME,
          due: v.nextLook ? { text: `次に見る ${v.nextLook.slice(5).replace("-", "/")}`, over: v.overLine } : null,
          href: "/kpi/red",
          action: "一覧を開く",
        });
      if (!mine.length && c.needsOwner)
        out.push({ ...base, id: c.id, title: c.name, detail: c.needsOwner, sig: "red", turn: "owner", who: OWNER_NAME, due: null });
      else if (sig === "red" || sig === "yellow")
        out.push({
          ...base,
          id: `${c.id}:tantou`,
          title: c.name,
          detail: c.valueLabel ?? c.detail ?? "",
          sig: mine.length ? "yellow" : sig,
          turn: "tantou",
          who: CARD_WHO[c.id] ?? DEFAULT_WHO,
          due: null,
        });
      continue;
    }
    const mine = ownerReason(c, extra);
    if (mine) {
      out.push({
        ...base,
        id: c.id,
        title: mine.title ?? c.name,
        detail: mine.detail,
        value: mine.value ?? base.value,
        sig: mine.sig ?? (sig === "yellow" ? "yellow" : "red"),
        turn: "owner",
        who: OWNER_NAME,
        due: mine.due,
        action: base.href ? (mine.action ?? "開く") : null,
      });
      continue;
    }
    if (sig === "red" || sig === "yellow")
      out.push({
        ...base,
        id: c.id,
        title: c.name,
        detail: c.issue ?? c.valueLabel ?? c.detail ?? "",
        sig,
        turn: "tantou",
        who: CARD_WHO[c.id] ?? DEFAULT_WHO,
        due: null,
      });
  }
  // 任せる候補: 決めるのは松野さん（候補が出た時だけ・判断の枚）
  const kinds = extra.delegate?.kinds ?? [];
  if (kinds.length)
    out.push({
      id: "delegate",
      board: "judge",
      title: `任せる候補が ${kinds.length}種類できた`,
      detail: `${kinds.join("・")}（おすすめ通りに選ばれた率が高い問い・直近30日）`,
      value: `${kinds.length}種類`,
      sig: "yellow",
      turn: "owner",
      who: OWNER_NAME,
      due: null,
      href: "/kpi/all#decision-volume",
      action: "候補を見る",
    });
  // 松野さんの番 → 担当。その中は 赤 → 黄、期日を過ぎた物が先
  return out
    .map((x, i) => ({ x, i }))
    .sort(
      (a, b) =>
        (a.x.turn === "owner" ? 0 : 1) - (b.x.turn === "owner" ? 0 : 1) ||
        SIGNAL_ORDER[a.x.sig] - SIGNAL_ORDER[b.x.sig] ||
        (a.x.due?.over ? 0 : 1) - (b.x.due?.over ? 0 : 1) ||
        a.i - b.i,
    )
    .map((p) => p.x);
}

/** 行に出すアイテムの番号の数（残りは「ほか N件」） */
export const WAIT_ITEMS_TOP = 4;

/** 線を越えた待ちを、アイテムの番号で名指しする（行とアイテムを番号でつなぐ。締めの分 C2）。無ければ空 */
export function waitItemsText(items: { n: number; days: number }[] | undefined | null): string {
  const list = (items ?? []).filter((i) => Number.isInteger(i.n) && i.n > 0);
  if (!list.length) return "";
  const head = list.slice(0, WAIT_ITEMS_TOP).map((i) => `アイテム${i.n}（${i.days}日）`);
  return `。Orca の線の外: ${head.join("・")}${list.length > WAIT_ITEMS_TOP ? `ほか ${list.length - WAIT_ITEMS_TOP}件` : ""}`;
}

/** タブに出す数＝その枚の「松野さんの番」の数。要対応は全部の合計 */
export function tabCounts(items: TurnItem[]): Record<BoardId, number> {
  const n: Record<BoardId, number> = { todo: 0, judge: 0, stuck: 0, work: 0, ai: 0, estate: 0, ask: 0, tokens: 0, value: 0 };
  for (const it of items) {
    if (!isMine(it)) continue;
    n[it.board] += 1;
    n.todo += 1;
  }
  return n;
}

export function boardItems(items: TurnItem[], board: BoardId): TurnItem[] {
  return board === "todo" ? items : items.filter((i) => i.board === board);
}

/* ---------- 上段の大きな数字（1枚3つまで） ---------- */

export type Ban = {
  label: string;
  /** 数字の部分（元が無ければ「元なし」） */
  value: string;
  unit: string;
  sig: KpiSignal;
  /** 前回比・目標などの1行 */
  note: string | null;
  spark: (number | null)[];
  goal: number | null;
  href: string | null;
  /** いつの値か（小さく出す。大家業とお金の札。無ければ出さない） */
  asOf?: string | null;
  /** 何を数えているか・単位（初めて見る人向けの短い説明。無ければ出さない） */
  scope?: string;
};

export const BAN_MAX = 3;
/** 「全部の数字の赤」から1操作で行く先（長い画面を赤だけに絞った一覧） */
export const RED_LIST_HREF = "/kpi/all?sig=red";
export const NO_SOURCE = "元なし";

/** 「94.5%」→ 94.5 と %。頭の「残 」は見出しに書くので外す。数字で始まらない物（収集が停止 など）はそのまま */
export function splitValue(text: string): { value: string; unit: string } {
  const m = /^([+\-−]?\d[\d,.]*)(.*)$/.exec(text.trim().replace(/^残\s*/, ""));
  return m ? { value: m[1], unit: m[2].trim() } : { value: text.trim(), unit: "" };
}

export function banFromCard(c: KpiCard, label?: string): Ban {
  const sig = kpiSignal(c);
  const noSource = c.state === "unconnected" || c.state === "preparing";
  const d = noSource ? null : deltaLine(c);
  return {
    label: label ?? c.valueLabel ?? c.name,
    ...(noSource ? { value: NO_SOURCE, unit: "" } : splitValue(c.value)),
    sig,
    note: noSource ? (c.detail ?? null) : [d?.text.replace(/^（|）$/g, ""), c.goal != null ? `目標 ${c.goal}${c.unit ?? ""}` : null].filter(Boolean).join("・") || null,
    spark: noSource ? [] : c.spark,
    goal: c.goal ?? null,
    href: c.href ?? null,
  };
}

/** 枚ごとの大きな数字に使うカード（この順・3つまで）。無いカードは飛ばさず「元なし」で出す */
const BAN_CARDS: Record<ThemeBoardId, { id: string; label: string }[]> = {
  value: [],
  judge: [
    { id: "owner_wait", label: "判断待ちの日数（中央値）" },
    { id: "decision_review_due", label: "見直し待ちの判断" },
    { id: "decision_volume", label: "松野さんの判断（直近7日）" },
  ],
  stuck: [
    { id: "red_streaks", label: "今赤の信号" },
    { id: "schedule_health", label: "定時実行：正常の割合" },
    { id: "backup_health", label: "バックアップ（周期どおり）" },
  ],
  work: [
    { id: "todoist_counts", label: "Todoist の残り" },
    { id: "overdue_backlog", label: "期日切れ" },
    { id: "flow", label: "残っている仕事（Orca＋Todoist）" },
  ],
  ai: [
    { id: "ai_usage", label: "使用量を読めない枠" },
    { id: "agent_pace", label: "社員づくり（先週）" },
  ],
};

/**
 * 主要 KPI（/kpi の1枚目の上段・アイテム592・2027-01-02 松野さん）＝テーマの枚の大きな数字に使っているカード（この順）。
 * 別の一覧を持たない（枚の大きな数字を変えれば、1枚目の上段も同じに変わる）。
 */
export const PRIMARY_KPIS: { id: string; label: string; board: ThemeBoardId }[] = (Object.entries(BAN_CARDS) as [ThemeBoardId, { id: string; label: string }[]][]).flatMap(([board, list]) =>
  list.slice(0, BAN_MAX).map((x) => ({ ...x, board })),
);

const missingBan = (label: string): Ban => ({ label, value: NO_SOURCE, unit: "", sig: "none", note: null, spark: [], goal: null, href: null });

export function boardBans(board: BoardId, cards: KpiCard[], items: TurnItem[], extra: BoardExtra = {}): Ban[] {
  if (board === "value") return valueBans(extra.value ?? null);
  if (board === "todo") {
    const mine = items.filter(isMine);
    const red = mine.filter((i) => i.sig === "red").length;
    const others = items.filter((i) => i.turn === "tantou").length;
    const allRed = cards.filter((c) => kpiSignal(c) === "red").length;
    return [
      {
        label: `自分の対応（${OWNER_NAME}の番）`,
        value: String(mine.length),
        unit: "件",
        sig: red ? "red" : mine.length ? "yellow" : "green",
        note: mine.length ? `赤 ${red}・黄 ${mine.length - red}` : "対応なし",
        scope: "松野さんの判断・操作待ちの行の数（1行＝1件）",
        spark: [],
        goal: 0,
        href: null,
      },
      {
        label: "全部の数字の赤",
        value: String(allRed),
        unit: "個",
        sig: allRed ? "red" : "green",
        note: allRed ? `${cards.length}個のうち。押すと赤の一覧` : `${cards.length}個のうち赤は無し`,
        scope: "全部の数字（KPIの数字カード）のうち、赤の数字の個数",
        spark: [],
        goal: 0,
        href: RED_LIST_HREF,
      },
      { label: "担当が持っている赤・黄", value: String(others), unit: "件", sig: "none", note: others ? `${OWNER_NAME}は見るだけでよい` : "対応なし", scope: "担当者が持っている赤・黄の行の数（1行＝1件）", spark: [], goal: null, href: null },
    ];
  }
  // 大家業とお金の札は lib/kpiEstate.ts の estateTiles が作る（数え方が違う）
  // 質問の札は lib/kpiAsk.ts の askBans
  if (noTurnBoard(board)) return [];
  const byId = new Map(cards.map((c) => [c.id, c]));
  return BAN_CARDS[board].slice(0, BAN_MAX).map(({ id, label }) => {
    const c = byId.get(id);
    return c ? banFromCard(c, label) : missingBan(label);
  });
}

/* ---------- 集計範囲の照合（自分の対応 と 全部の数字の赤） ---------- */

/** 行の id → 元のカードの id。カードから来ていない行（任せる候補）は null */
export function rowCardId(rowId: string): string | null {
  if (rowId === "delegate" || rowId.startsWith("value:advance:")) return null;
  if (rowId.startsWith("value:")) return rowId.replace("value:","value_");
  if (rowId.startsWith("red:")) return "red_streaks";
  return rowId.replace(/:tantou$/, "");
}

export type ScopeCheck = {
  /** 自分の対応（行の数） */
  mine: number;
  /** 全部の数字の赤（数字の数。月1の物も数える） */
  allRed: number;
  /** 対象が同じ（赤の数字が全部自分の対応で、自分の対応が全部赤の数字から1行ずつ） */
  same: boolean;
  /** 赤の数字の行き先 */
  red: { mine: number; done: number; tantou: number; later: number; monthly: number };
  /** 自分の対応の出どころ（行の数） */
  rows: { red: number; yellow: number; other: number; notCard: number; extra: number };
  /** 画面に出す文（1行目＝そろっているか。違う時は差の理由が続く） */
  lines: string[];
};

/**
 * 「自分の対応」（行）と「全部の数字の赤」（数字）は数える物が違う。同じ時点の同じ読み込みから、
 * 赤の数字がどこへ行ったか・自分の対応がどこから来たかを数え、合わない分の理由を文にする。
 * items は押したボタンを効かせた後の一覧（applyActions の後）。
 */
export function scopeCheck(cards: KpiCard[], items: TurnItem[]): ScopeCheck {
  const byCard = new Map<string, TurnItem[]>();
  for (const it of items) {
    const id = rowCardId(it.id);
    if (id == null) continue;
    byCard.set(id, [...(byCard.get(id) ?? []), it]);
  }
  const sigOf = new Map(cards.map((c) => [c.id, kpiSignal(c)]));
  const red = { mine: 0, done: 0, tantou: 0, later: 0, monthly: 0 };
  let allRed = 0;
  for (const c of cards) {
    if (sigOf.get(c.id) !== "red") continue;
    allRed += 1;
    if (cardBoard(c.id) === "monthly") red.monthly += 1;
    else {
      const rows = byCard.get(c.id) ?? [];
      if (rows.some(isMine)) red.mine += 1;
      else if (rows.some((r) => r.turn === "owner")) red.done += 1;
      else if (rows.length) red.tantou += 1;
      else red.later += 1;
    }
  }
  const mine = items.filter(isMine);
  const rows = { red: 0, yellow: 0, other: 0, notCard: 0, extra: 0 };
  const seen = new Set<string>();
  for (const it of mine) {
    const id = rowCardId(it.id);
    if (id == null) {
      rows.notCard += 1;
      continue;
    }
    if (seen.has(id)) rows.extra += 1;
    seen.add(id);
    const s = sigOf.get(id);
    rows[s === "red" ? "red" : s === "yellow" ? "yellow" : "other"] += 1;
  }
  const same = allRed === mine.length && red.mine === allRed && rows.red === mine.length && rows.extra === 0;
  const lines: string[] = [];
  if (same) lines.push(allRed ? `対象は同じです。赤の数字 ${allRed}個が、そのまま自分の対応 ${mine.length}件です。` : "自分の対応も、赤の数字もありません（対応なし）。");
  else {
    lines.push("数える物が違います。自分の対応は「行」（黄や数字でない物も入る）、全部の数字の赤は「数字」（担当の物・月1の物も入る）。");
    const r = [
      red.mine ? `自分の対応 ${red.mine}個` : "",
      red.tantou ? `担当が持っている ${red.tantou}個` : "",
      red.monthly ? `${MONTHLY_LABEL} ${red.monthly}個` : "",
      red.done ? `済みにした ${red.done}個` : "",
      red.later ? `あとでにした ${red.later}個` : "",
    ].filter(Boolean);
    lines.push(allRed ? `赤の数字 ${allRed}個の行き先: ${r.join("・")}。` : "赤の数字は 0個。");
    const m = [
      rows.red ? `赤の数字から ${rows.red}件` : "",
      rows.yellow ? `黄の数字から ${rows.yellow}件` : "",
      rows.other ? `目標が未定・良好の数字から ${rows.other}件` : "",
      rows.notCard ? `数字でない物（任せる候補）${rows.notCard}件` : "",
    ].filter(Boolean);
    lines.push(mine.length ? `自分の対応 ${mine.length}件の出どころ: ${m.join("・")}${rows.extra ? `（うち ${rows.extra}件は、1つの数字から2件目より後の行）` : ""}。` : "自分の対応は 0件（対応なし）。");
  }
  return { mine: mine.length, allRed, same, red, rows, lines };
}

/* ---------- iPhone 幅の2枚目から: 件数とリンクだけ（締めの分 C4） ---------- */

export type PhoneCount = { id: "mine" | "tantou" | "later"; label: string; n: number; sig: KpiSignal; note: string };
export type PhoneLink = { label: string; href: string; main: boolean };
export type PhoneDigest = { counts: PhoneCount[]; links: PhoneLink[] };

/**
 * iPhone 幅では、2枚目から（判断・止まっている物・仕事の流れ・AI と育ち）を件数とリンクに絞る。
 * 判断は入口の1枚目（要対応）のカードでする。この枚の松野さんの番は全部1枚目にも出ているので、見落としは増えない。
 * - 件数: この枚の松野さんの番（赤・黄の内訳）／担当が持っている赤・黄／あとでにして隠している数（全部の枚の合計。0 の時は出さない）
 * - リンク: 番があれば先頭に「要対応で答える」。続けて、大きな数字の元の画面（同じ先は1回だけ）と、全部の数字
 * 1枚目（todo）には使わない（空を返す）。
 */
export function phoneDigest(board: BoardId, items: TurnItem[], bans: Ban[], hidden = 0): PhoneDigest {
  if (board === "todo" || noTurnBoard(board)) return { counts: [], links: [] };
  const here = boardItems(items, board);
  const mine = here.filter(isMine);
  const red = mine.filter((i) => i.sig === "red").length;
  const others = here.filter((i) => i.turn === "tantou");
  const oRed = others.filter((i) => i.sig === "red").length;
  const counts: PhoneCount[] = [
    { id: "mine", label: `${OWNER_NAME}の番`, n: mine.length, sig: red ? "red" : mine.length ? "yellow" : "green", note: mine.length ? `赤 ${red}・黄 ${mine.length - red}` : "対応なし" },
    { id: "tantou", label: "担当が持っている赤・黄", n: others.length, sig: "none", note: others.length ? `赤 ${oRed}・黄 ${others.length - oRed}。見るだけでよい` : "対応なし" },
  ];
  if (hidden > 0) counts.push({ id: "later", label: "あとでにした（全部の枚）", n: hidden, sig: "none", note: "明日の朝まで隠している" });
  const links: PhoneLink[] = [];
  const seen = new Set<string>();
  const add = (label: string, href: string | null, main = false) => {
    if (!href || !/^\/(?!\/)/.test(href) || seen.has(href)) return;
    seen.add(href);
    links.push({ label, href, main });
  };
  if (mine.length) add(`要対応で答える（${mine.length}件）`, "/kpi", true);
  for (const b of bans.slice(0, BAN_MAX)) add(b.label, b.href);
  add("全部の数字", "/kpi/all");
  if (!mine.length) add("要対応（1枚目）へ戻る", "/kpi");
  return { counts, links };
}

/* ---------- 結論の1行（各枚の頭） ---------- */

/** その枚で「何が言えるか」を1行で。数えた数だけで作る（AI は呼ばない） */
export function conclusion(board: BoardId, items: TurnItem[], cards: KpiCard[]): string {
  const here = boardItems(items, board);
  const mine = here.filter(isMine);
  const others = here.filter((i) => i.turn === "tantou");
  const red = others.filter((i) => i.sig === "red").length;
  const tail = others.length ? `担当が持っている赤 ${red}件・黄 ${others.length - red}件。` : "";
  if (board === "todo") {
    if (!mine.length) return `今は松野さんの番はありません。${tail}`;
    return `松野さんの番は ${mine.length}件。一番急ぐのは「${mine[0].title}」。${tail}`;
  }
  if (mine.length) return `松野さんの番が ${mine.length}件（「${mine[0].title}」${mine.length > 1 ? "ほか" : ""}）。${tail}`;
  if (others.length) return `松野さんの番は無し。${tail}一番悪いのは「${others[0].title}」。`;
  const own = cards.filter((c) => cardBoard(c.id) === board);
  const none = own.filter((c) => kpiSignal(c) === "none").length;
  return `赤も黄も無し。${own.length - none}件が目標どおり${none ? `・${none}件は目標が未定か元なし` : ""}。`;
}

/* ---------- 全部の数字（小さな札）: 要対応の枚の右に、枚ごとにまとめて出す ---------- */

/** 数字の確かさの札: 古い（取れた時刻が古い・欠けあり）／未取得（元が無い・準備中） */
export type FreshFlag = "stale" | "missing" | null;
export const FRESH_TEXT: Record<Exclude<FreshFlag, null>, string> = { stale: "古い", missing: "未取得" };

export function freshFlag(c: Pick<KpiCard, "state" | "stale">): FreshFlag {
  if (c.state === "unconnected" || c.state === "preparing") return "missing";
  return c.stale ? "stale" : null;
}

/** 取れた時刻の字（lib/kpiLoad.ts が入れた「集計 3時間前」など）。無い物は null */
export function freshText(c: Pick<KpiCard, "freshness">): string | null {
  const t = (c.freshness ?? "").trim();
  return t && t !== "—" ? t : null;
}

export const tileName = (c: KpiCard) => (c.id.startsWith("project_") ? c.name.replace(/^プロジェクト：/, "") : c.name.split(/[（：]/)[0]);

export type Tile = { id: string; name: string; value: string; sig: KpiSignal; href: string; fresh: string | null; flag: FreshFlag };
export type TileGroup = { id: ThemeBoardId | "monthly"; label: string; href: string; tiles: Tile[] };

export const MONTHLY_LABEL = "月1で見る物";

export function tileGroups(cards: KpiCard[]): TileGroup[] {
  const groups: TileGroup[] = [
    ...BOARDS.filter((b) => b.id !== "todo" && !noTurnBoard(b.id)).map((b) => ({ id: b.id as TileGroup["id"], label: b.label, href: `/kpi?b=${b.id}`, tiles: [] as Tile[] })),
    { id: "monthly", label: MONTHLY_LABEL, href: "/kpi/all", tiles: [] },
  ];
  for (const c of cards) {
    const g = groups.find((x) => x.id === cardBoard(c.id));
    if (!g) continue;
    const noSource = c.state === "unconnected" || c.state === "preparing";
    g.tiles.push({ id: c.id, name: tileName(c), value: noSource ? NO_SOURCE : c.value, sig: kpiSignal(c), href: `/kpi/metric/${encodeURIComponent(c.id)}`, fresh: freshText(c), flag: freshFlag(c) });
  }
  return groups.filter((g) => g.tiles.length);
}

export type FreshNote = { id: string; name: string; fresh: string | null; href: string };

/** 古い数字・未取得の数字の一覧（引き出しを閉じていても、いつも見える所に出す）。月1の物も入れる */
export function freshNotes(cards: KpiCard[]): { stale: FreshNote[]; missing: FreshNote[] } {
  const out = { stale: [] as FreshNote[], missing: [] as FreshNote[] };
  for (const c of cards) {
    const f = freshFlag(c);
    if (f) out[f].push({ id: c.id, name: tileName(c), fresh: freshText(c), href: `/kpi/metric/${encodeURIComponent(c.id)}` });
  }
  return out;
}

/* ---------- 線の決め方（全部の数字の引き出しに1行ずつ出す。締めの分 C3） ---------- */

/** 続いている赤の一覧（赤の信号は、この画面が正） */
export const RED_SIGNALS_HREF = "/kpi/red";

export type LineDef = {
  id: "wait" | "wait_from" | "delegate" | "red_list" | "color";
  label: string;
  text: string;
  /** まだ決まっていない線（「仮」の札を付ける） */
  draft: boolean;
  href: string | null;
};

/**
 * 色や候補を決めている線を、画面に1行ずつ出す。数は引数（判定に使っている定数そのもの）から作るので、判定とずれない。
 * - 待ちの線・待ち日数の起点・赤の一覧＝決まっている物
 * - 任せる線・数字の色の線＝仮（決めるのは松野さん）
 * redLineDays が null の時（続いている赤の設定を読めない）は、日数を書かない。
 */
export function lineDefs(o: { delegateMinN: number; delegateMinRate: number; redLineDays: number | null }): LineDef[] {
  return [
    {
      id: "wait",
      label: "待ちの線",
      text: `判断待ちは ${WAIT_LINE}日を越えたら黄。赤にするのは締切が近い物だけ（12/19 の決定）。待ちには締切の元がまだ無いので、今は赤にしていない。`,
      draft: false,
      href: null,
    },
    {
      id: "wait_from",
      label: "待ち日数の起点",
      text: "Orca のアイテムは最後に動いた時刻から、デスクの確認待ちは受け取った時刻から、今まで。",
      draft: false,
      href: null,
    },
    {
      id: "delegate",
      label: "任せる線",
      text: `おすすめ通りに選ばれた率が ${o.delegateMinRate}% 以上。分母＝直近30日に、Orca のアイテムでボットがおすすめを付けて聞き、ボタンで答えた問い（問いの種類ごと。「その他」の文・見送り・おすすめ無しは入れない）。対象＝${o.delegateMinN}件以上ある種類。候補を出すだけで、任せるかは${OWNER_NAME}が決める。`,
      draft: true,
      href: "/kpi/all#decision-volume",
    },
    {
      id: "red_list",
      label: "赤の一覧",
      text: `続いている赤は「続いている赤」の一覧が正${o.redLineDays != null ? `（赤が出てから ${o.redLineDays}日目で${OWNER_NAME}へ上げる）` : ""}。このボードの「今赤の信号」と${OWNER_NAME}の判断待ちの行も、同じ表の段階から出している。`,
      draft: false,
      href: RED_SIGNALS_HREF,
    },
    {
      id: "color",
      label: "数字の色",
      text: `目標に届かない数字は黄。達成が半分に届かないか、2回続けて悪くなったら赤。${OWNER_NAME}の操作待ちがある数字は赤。目標がまだ無い数字は灰（未定）。`,
      draft: true,
      href: RED_LIST_HREF,
    },
  ];
}

/* ---------- 次の一手（1枚目の頭の大きい札） ---------- */

/**
 * 自分の対応のうち一番急ぐ1件を「次の一手」として抜き出す。抜いた1件は下の列に重ねて出さない。
 * 済みにした行（薄く出す行）は次の一手にしない。自分の対応が無ければ next は null（画面は「対応なし」）。
 */
export function nextStep(items: TurnItem[]): { next: TurnItem | null; rest: TurnItem[]; left: number } {
  const owner = items.filter((i) => i.turn === "owner");
  const next = owner.find(isMine) ?? null;
  const rest = owner.filter((i) => i !== next);
  return { next, rest, left: rest.filter(isMine).length };
}

/** 状態ごとの数（帯に使う）。月1の物も数える */
export function sigCounts(cards: KpiCard[]): Record<KpiSignal, number> {
  const n: Record<KpiSignal, number> = { red: 0, yellow: 0, green: 0, none: 0 };
  for (const c of cards) n[kpiSignal(c)] += 1;
  return n;
}

/* ---------- 判断の枚・止まっている物の枚の中身 ---------- */

export type WaitBucket = { label: string; n: number; over: boolean };

/** 待ちの日数を 4つの箱に分ける（線＝3日。線の外は over） */
export function waitBuckets(days: number[]): WaitBucket[] {
  const b: WaitBucket[] = [
    { label: "1日まで", n: 0, over: false },
    { label: `1〜${WAIT_LINE}日`, n: 0, over: false },
    { label: `${WAIT_LINE}〜7日`, n: 0, over: true },
    { label: "7日より長い", n: 0, over: true },
  ];
  for (const d of days) {
    if (!Number.isFinite(d)) continue;
    b[d <= 1 ? 0 : d <= WAIT_LINE ? 1 : d <= 7 ? 2 : 3].n += 1;
  }
  return b;
}

export type RedRow = { id: string; title: string; days: number; over: boolean; stage: string; mine: boolean; pct: number; linePct: number };

/** 今赤の信号を、続いた日数の長い順に top 件。棒の長さは一番長い物を 100 にした割合 */
export function redRows(views: RedView[], lineDays: number, stageLabel: Record<string, string>, top = 8): { rows: RedRow[]; rest: number } {
  const open = views.filter((v) => v.is_open).sort((a, b) => b.days - a.days);
  const max = Math.max(lineDays, ...open.map((v) => v.days), 1);
  return {
    rows: open.slice(0, top).map((v) => ({
      id: v.id,
      title: v.title,
      days: v.days,
      over: v.overLine,
      stage: stageLabel[v.stage] ?? v.stage,
      mine: v.stage === "owner",
      pct: Math.round((100 * v.days) / max),
      linePct: Math.round((100 * lineDays) / max),
    })),
    rest: Math.max(0, open.length - top),
  };
}

/* ---------- 掘り下げ（1つの数字の画面）: 決め方と元 ---------- */

/** 目標・鮮度・元・定義を、空の物は出さずに並べる。定義がまだ案の時は目標にそう書く */
export function drillFacts(c: Pick<KpiCard, "target" | "draft" | "freshness" | "stale" | "source" | "definition">): { label: string; text: string }[] {
  return [
    { label: "目標", text: c.target ? `${c.target}${c.draft ? "（定義案。決めるのは松野さん）" : ""}` : "" },
    { label: "鮮度", text: c.freshness ? `${c.freshness}${c.stale ? "（古い・欠けあり）" : ""}` : "" },
    { label: "データ元", text: c.source },
    { label: "定義", text: c.definition },
  ].filter((f) => f.text);
}

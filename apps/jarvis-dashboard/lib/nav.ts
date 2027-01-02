/** サイドバー／⌘K 共通のナビ定義 */

export type NavItem = {
  href: string;
  label: string;
  external?: boolean;
  /** components/Icon の名前（Personal Board の線アイコン） */
  icon?: string;
};
export type NavGroup = { title: string; items: NavItem[] };

/** 別アプリ。ダッシュボード内に /trade は置かない */
/** @deprecated 互換エイリアス — KURASHIFT_URL を使う */
export const TRADE_DESK_URL =
  process.env.NEXT_PUBLIC_KURASHIFT_URL ||
  process.env.NEXT_PUBLIC_TRADE_DESK_URL ||
  "https://jarvis-trade-desk.vercel.app";

export const KURASHIFT_URL = TRADE_DESK_URL;

/** 星取表の正本は KURASHIFT（アイテム652）。旧 /hoshitori は next.config.js でここへ転送する */
export const HOSHITORI_URL = `${KURASHIFT_URL}/realestate/hoshitori`;

/** 312/313 判断 UI（別アプリ。ダッシュにルートを足さない） */
export const LOOPWARE_URL =
  process.env.NEXT_PUBLIC_LOOPWARE_URL ||
  process.env.JARVIS_LOOPWARE_URL ||
  "https://jarvis-loopware.vercel.app";

/**
 * B+A: グループ見出し＋分かりやすい名前。
 * ホームはサイドバー最上段に固定（「見る」より前。他項目をホームより上に差し込まない）。
 * お金グループ先頭は Zaim Watch（収支・数値と同列の確認入口）。
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    title: "見る",
    items: [
      // 処理は判断デスク（loopware /desk）へ。処理キュー／パートナー／その他メールは
      // 2026-11-17 松野さん決定でメニューから外した（URL と /mail の下のリンクからは開ける）
      // 2026-12-08: 仕組みが回っているかを数字でまとめて見る入口（アイテム366）
      { href: "/kpi", label: "KPI", icon: "chart" },
      // 2026-12-11: 全室の定時が動いている証拠（アイテム419）。Slack の報告を減らした代わりにここで見る
      { href: "/schedule-watch", label: "定時の見張り", icon: "clock" },
      { href: "/mail", label: "メールの振り返り", icon: "mail" },
      // 2026-11-20: 台帳（comm_items）から相手ごとの直近やり取り。返信は判断デスクで
      { href: "/partners", label: "パートナーのやり取り", icon: "partner" },
      { href: "/openchat", label: "神大家オプチャ", icon: "chat" },
      { href: "/situation", label: "状況ウォッチ", icon: "watch" },
      // 2026-11-25: Grok が見つけた管理会社候補の状態（新規／重複／送信待ち／送信済み）。読む画面
      { href: "/grok-candidates", label: "Grokの候補", icon: "users" },
      { href: "/review", label: "週次レビュー", icon: "loop" },
      // 2027-01-02: ミッションごとに何を決めたか（アイテム865）
      { href: "/missions", label: "ミッションの結論", icon: "decide" },
      { href: "/kotoba", label: "ことばの棚", icon: "book" },
      // 2026-12-09: 大佐が返事に添えたもじり・格言を週ごとに振り返る（アイテム382）
      { href: "/taisa-goroku", label: "大佐語録", icon: "spark" },
      { href: "/archive", label: "処理済み", icon: "archive" },
    ],
  },
  {
    title: "タスク",
    items: [
      { href: "/kamiooya", label: "神大家運営", icon: "users" },
      { href: "/kanji", label: "飲み会幹事", icon: "beer" },
      { href: "/glucon", label: "グルコン報告", icon: "file" },
      { href: "/properties", label: "所有物件", icon: "building" },
      { href: "/kodate", label: "戸建て購入", icon: "house" },
      // 2026-12-26: 物件ごとの進み具合（資料請求→運営相談→内見→指値→融資）の○×（アイテム607）
      { href: HOSHITORI_URL, label: "星取表", external: true, icon: "house" },
      // 2026-12-11: 一次調査の記録を市区町村と調査月で比べる地図（アイテム365）
      { href: "/property-map", label: "物件の地図", icon: "house" },
      // 2027-01-02: 物件の番号と、番号につながる取引の行・保留の行（読むだけ・アイテム861）
      { href: "/property-numbers", label: "物件の番号", icon: "house" },
      { href: "/ai-raimo", label: "AI推進・Raimo", icon: "ai" },
      { href: "/kazoku", label: "家族タスク", icon: "heart" },
    ],
  },
  {
    title: "調べる・作る",
    items: [
      { href: "/materials", label: "資料ハブ", icon: "folder" },
      { href: "/kiso-transcripts", label: "基礎講座・文字起こし", icon: "book" },
      { href: "/purchase-compare", label: "購入比較", icon: "cart" },
      { href: "/go/loopware?to=/", label: "Nody（ループウェア）", external: true, icon: "grid" },
      { href: "/apps", label: "アプリ・プロンプト集", icon: "grid" },
      { href: "/agent-team", label: "AIエージェントチーム", icon: "bolt" },
      { href: "/notebooklm", label: "NotebookLM", icon: "book" },
      // 2026-12-26: ChatGPT の Mac 画面操作。呼び出し方・登録の状態・頼んだ仕事（アイテム651）
      { href: "/skydive", label: "スカイダイブ", icon: "mic" },
    ],
  },
  {
    title: "お金",
    items: [
      { href: "/zaim", label: "Zaim Watch", icon: "wallet" },
      { href: KURASHIFT_URL, label: "KURASHIFT", external: true, icon: "pie" },
      { href: "/etc", label: "ETC", icon: "car" },
      { href: "/vpoint", label: "Vポイント", icon: "gift" },
      { href: "/yen", label: "円動向", icon: "yen" },
      { href: "/rent-step", label: "家賃ステップ", icon: "trend" },
      { href: "/metrics", label: "収支・数値", icon: "chart" },
      { href: "/billing", label: "サブスク・課金", icon: "card" },
      // 2026-11-22: プランを上げ下げする判断用。Mac が写した4者の枠（611）
      { href: "/ai-usage", label: "AI 使用量", icon: "ai" },
      // 2026-12-06: 4者（大佐・番頭・ホーク・ジュゲム）の当番・不在・交代の記録と週ごとの回数
      { href: "/agent-handoffs", label: "交代の今と履歴", icon: "users" },
      // 2026-11-28: 方針 v8（戦略・戦術・戦力）と戦力の月ごとの推移（アイテム140）
      { href: "/policy", label: "方針", icon: "decide" },
    ],
  },
  {
    title: "からだ",
    items: [
      { href: "/quiet-edge", label: "Quiet Edge", icon: "moon" },
      { href: "/performance/work", label: "仕事", icon: "briefcase" },
      { href: "/performance/move", label: "運動", icon: "run" },
    ],
  },
];

export const HOME_NAV: NavItem = { href: "/", label: "ホーム", icon: "home" };

export function flatNavItems(): NavItem[] {
  return [HOME_NAV, ...NAV_GROUPS.flatMap((g) => g.items)];
}

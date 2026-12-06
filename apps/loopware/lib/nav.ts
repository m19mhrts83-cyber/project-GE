/**
 * 上部タブ（2026-12-05）。4つに固定し、どの画面もどれか1つのタブの下に置く。
 * 今いる場所は「タブ（太字・下線）＋その下の行の現在の画面（塗り）」で示す。
 * 今の行き来（ハブのリンク・下部タブ）から決めた:
 *   ホーム … ハブと、毎日は開かない画面（Zaim・資料・画面の好み）
 *   デスク … その場で決める画面（メール・物件・まとめて・見落とし・下書き・312 入口）
 *   残り   … 決めきれなかった・片付けが残っているもの（残り・次の一手・313 出口）
 *   週次   … 週に1回の画面（今週の9件・今週の学び・週1のレビュー）
 */
export type NavTabKey = "home" | "desk" | "left" | "week";

export type NavPage = { key: string; label: string; href: string; tab: NavTabKey; match: (path: string, q: URLSearchParams) => boolean };

export const NAV_TABS: { key: NavTabKey; label: string; href: string }[] = [
  { key: "home", label: "ホーム", href: "/" },
  { key: "desk", label: "デスク", href: "/desk?surface=triage" },
  { key: "left", label: "残り", href: "/desk?surface=triage&view=left" },
  { key: "week", label: "週次", href: "/week" },
];

const under = (base: string) => (p: string) => p === base || p.startsWith(`${base}/`);

export const NAV_PAGES: NavPage[] = [
  { key: "hub", label: "ハブ", href: "/", tab: "home", match: (p) => p === "/" },
  { key: "zaim", label: "Zaim", href: "/zaim", tab: "home", match: under("/zaim") },
  { key: "slides", label: "資料づくり", href: "/slides", tab: "home", match: under("/slides") },
  { key: "uiux", label: "画面の好み", href: "/uiux", tab: "home", match: under("/uiux") },

  { key: "desk", label: "メール", href: "/desk?surface=triage", tab: "desk", match: (p, q) => under("/desk")(p) && q.get("view") !== "left" },
  { key: "deals", label: "物件", href: "/deals", tab: "desk", match: under("/deals") },
  { key: "all", label: "まとめて", href: "/all", tab: "desk", match: under("/all") },
  { key: "misses", label: "見落とし", href: "/misses?surface=triage", tab: "desk", match: under("/misses") },
  { key: "drafts", label: "下書き", href: "/drafts", tab: "desk", match: under("/drafts") },
  { key: "312", label: "312入口", href: "/312", tab: "desk", match: under("/312") },

  { key: "left", label: "次の一手", href: "/desk?surface=triage&view=left", tab: "left", match: (p, q) => under("/desk")(p) && q.get("view") === "left" },
  { key: "313", label: "313出口", href: "/313", tab: "left", match: under("/313") },

  { key: "week", label: "今週の9件", href: "/week", tab: "week", match: under("/week") },
  { key: "rules", label: "今週の学び", href: "/rules", tab: "week", match: under("/rules") },
  { key: "review", label: "週1のレビュー", href: "/review", tab: "week", match: under("/review") },
];

/** 上部タブを出さない画面（入場の鍵の画面） */
export function navHidden(path: string): boolean {
  return path === "/login" || path.startsWith("/login/");
}

/** 今の場所。分からない画面はホームの下に置く（タブが1つも光らない状態を作らない） */
export function navState(path: string, search: string | URLSearchParams = ""): { tab: NavTabKey; page: NavPage | null; pages: NavPage[] } {
  const q = typeof search === "string" ? new URLSearchParams(search) : search;
  const page = NAV_PAGES.find((x) => x.match(path || "/", q)) ?? null;
  const tab = page?.tab ?? "home";
  return { tab, page, pages: NAV_PAGES.filter((x) => x.tab === tab) };
}

import { HOSHITORI_URL, NAV_GROUPS, type NavItem } from "./nav.ts";

export type SidebarGroup = {
  id: string;
  title: string;
  hrefs: string[];
  /** 閉じていても出す入口。利用実績で見直す時はここだけを変更する。 */
  frequent: string[];
};

// 左ナビ専用。検索パレットの分類・候補には影響させない。
export const SIDEBAR_GROUPS: SidebarGroup[] = [
  {
    id: "daily", title: "毎日・暮らし",
    hrefs: ["/kpi", "/mail", "/review", "/archive", "/kazoku", "/kanji", "/quiet-edge", "/performance/work", "/performance/move"],
    frequent: ["/kpi", "/mail"],
  },
  {
    id: "property", title: "大家業",
    hrefs: ["/properties", "/partners", "/kodate", HOSHITORI_URL, "/property-map", "/property-numbers", "/grok-candidates", "/kamiooya", "/openchat", "/glucon"],
    frequent: ["/properties", "/partners"],
  },
  {
    id: "ai", title: "AIチーム",
    hrefs: ["/agent-team", "/schedule-watch", "/missions", "/situation", "/go/loopware?to=/", "/ai-raimo", "/ai-usage", "/skydive", "/agent-handoffs", "/taisa-goroku", "/policy"],
    frequent: ["/agent-team", "/schedule-watch"],
  },
  {
    id: "money", title: "お金",
    hrefs: NAV_GROUPS.find((g) => g.title === "お金")!.items
      .filter((n) => !["/ai-usage", "/agent-handoffs", "/policy"].includes(n.href))
      .map((n) => n.href),
    frequent: ["/zaim", "/metrics"],
  },
  {
    id: "resources", title: "資料・設定",
    hrefs: ["/materials", "/kiso-transcripts", "/purchase-compare", "/apps", "/notebooklm", "/kotoba"],
    frequent: ["/materials"],
  },
];

export const SIDEBAR_STORAGE_KEY = "jarvis.sidebar.groups.v1";
export type SidebarExpanded = Record<string, boolean>;

export function parseSidebarExpanded(raw: string | null): SidebarExpanded {
  try {
    const value: unknown = JSON.parse(raw ?? "{}");
    if (!value || typeof value !== "object" || Array.isArray(value)) return {};
    return Object.fromEntries(SIDEBAR_GROUPS
      .filter((g) => typeof (value as SidebarExpanded)[g.id] === "boolean")
      .map((g) => [g.id, (value as SidebarExpanded)[g.id]]));
  } catch {
    return {};
  }
}

export function isNavActive(active: string, href: string): boolean {
  if (href === "/") return active === "/";
  return active === href || active.startsWith(href.endsWith("/") ? href : `${href}/`);
}

const itemsByHref = new Map(NAV_GROUPS.flatMap((g) => g.items).map((n) => [n.href, n]));

export function sidebarItems(group: SidebarGroup, expanded: boolean, active: string): NavItem[] {
  return group.hrefs.flatMap((href) => {
    const item = itemsByHref.get(href);
    return item && (expanded || group.frequent.includes(href) || (!item.external && isNavActive(active, href)))
      ? [item] : [];
  });
}

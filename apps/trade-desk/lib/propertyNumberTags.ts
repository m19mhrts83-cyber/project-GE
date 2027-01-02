/**
 * 物件の番号の札（読むだけ・ミッション013・アイテム861）。星取表・取引の一覧・引き出しが同じ物を使う。
 * 組み立てと探し方だけをここに置く（画面の部品からも読めるように、鍵や読み込みは持たない）。読み込みは lib/propertyNumberLoad.ts。
 *
 * 出す物：物件の番号（KD-0076 など）と、元の番号（神大家の No.336 など）。番号を付けずに残した行は「番号保留」の札と行の頭8桁。
 * 見送りの判断（行の状態）と、番号の保留は別の物なので、札も別にする。
 */
export type PnNumberRow = { property_no: string; property_id: string };
export type PnLinkRow = { deal_id: string; property_id: string; link_kind: string };
export type PnAliasRow = { deal_id: string; kind: string; value: string };
export type PnHoldRow = { deal_id: string; reason: string; resend_hold: boolean };
export type PnInput = { numbers: PnNumberRow[]; links: PnLinkRow[]; aliases: PnAliasRow[]; holds: PnHoldRow[] };

export const PN_HOLD_LABEL: Record<string, string> = {
  not_property: "物件でない",
  multi_property_mail: "1通に複数物件",
  missing_required: "必須の欄が空（県が読めない）",
  twin_unverified: "同じメールの裏付け待ち",
};

/** 1行（取引の一覧の1行）の番号。 */
export type DealTag = { nos: string[]; origins: string[]; hold: { reason: string; resend: boolean } | null };
/** numbered＝番号あり／hold＝番号保留／none＝番号の対象の外／unread＝番号の表を読めなかった（「番号なし」と見せない） */
export type TagState = "numbered" | "hold" | "none" | "unread";
/** 画面に出す形（カード・行・引き出しで同じ）。サーバーで作り、そのまま部品へ渡す。 */
export type TagView = {
  state: TagState;
  nos: string[];
  origins: string[];
  /** 番号保留の札の文（例「番号保留・物件でない・再送の保留」） */
  holdLabel: string | null;
  /** 番号保留の行の頭8桁（松野さんが行を見分ける手がかり） */
  holdIds: string[];
};
export type TagMap = Map<string, DealTag> | null;

/** 神大家の別名（地域#番号#月）から「No.336」を作る。形が違えば値のまま。 */
export function originLabel(value: string): string {
  const m = value.match(/#0*(\d+)#/);
  return m ? `No.${m[1]}` : value;
}

export function holdLabel(reason: string, resend: boolean): string {
  return `番号保留・${PN_HOLD_LABEL[reason] || reason}${resend ? "・再送の保留" : ""}`;
}

const uniq = (xs: string[]) => [...new Set(xs)];
const seqOf = (no: string) => Number(no.replace(/^[A-Za-z]+-?/, "")) || 0;
const byNo = (a: string, b: string) => seqOf(a) - seqOf(b) || a.localeCompare(b);

/** 行ごとの番号をまとめる（今つながっている・試しでない物だけを渡す）。 */
export function buildTags(input: PnInput): Map<string, DealTag> {
  const noOf = new Map(input.numbers.map((n) => [n.property_id, n.property_no]));
  const out = new Map<string, DealTag>();
  const get = (id: string) => {
    let t = out.get(id);
    if (!t) out.set(id, (t = { nos: [], origins: [], hold: null }));
    return t;
  };
  for (const l of input.links) {
    const no = noOf.get(l.property_id);
    if (no) get(l.deal_id).nos.push(no);
  }
  for (const a of input.aliases) if (a.kind === "kamiooya") get(a.deal_id).origins.push(originLabel(a.value));
  for (const h of input.holds) get(h.deal_id).hold = { reason: h.reason, resend: h.resend_hold };
  for (const t of out.values()) {
    t.nos = uniq(t.nos).sort(byNo);
    t.origins = uniq(t.origins);
  }
  return out;
}

/** 1枚のカード（同じ物件の行をまとめた組）や1行の見え方。ids の先頭が代表の行。 */
export function tagView(tags: TagMap, ids: string[]): TagView {
  if (!tags) return { state: "unread", nos: [], origins: [], holdLabel: null, holdIds: [] };
  const got = ids.map((id) => [id, tags.get(id)] as const);
  const nos = uniq(got.flatMap(([, t]) => t?.nos || [])).sort(byNo);
  const origins = uniq(got.flatMap(([, t]) => t?.origins || []));
  const held = got.filter(([, t]) => t?.hold);
  const first = held[0]?.[1]?.hold;
  return {
    state: nos.length ? "numbered" : held.length ? "hold" : "none",
    nos,
    origins,
    holdLabel: first ? holdLabel(first.reason, held.some(([, t]) => t!.hold!.resend)) : null,
    holdIds: held.map(([id]) => id.slice(0, 8)),
  };
}

/** 札の文を1行で（読み上げ・title 用）。 */
export function tagText(v: TagView): string {
  const parts: string[] = [];
  if (v.nos.length) parts.push(`物件の番号 ${v.nos.join("・")}`);
  if (v.origins.length) parts.push(`元の番号 ${v.origins.join("・")}`);
  if (v.holdLabel) parts.push(`${v.holdLabel}（行 ${v.holdIds.join("・")}）`);
  if (v.state === "none") parts.push("番号なし");
  if (v.state === "unread") parts.push("番号を読めませんでした");
  return parts.join("｜");
}

const norm = (s: string) => s.normalize("NFKC").toLowerCase().replace(/\s+/g, "");

/**
 * 探す。物件の番号（KD-0076・kd76）・元の番号（No.336・336）・行の頭8桁（aa38c041）・「保留」・題名の一部のどれでも当たる。
 * 番号と元の番号は、桁の0や大文字小文字が違っても同じ番号だけに当てる（No.336 で No.3361 には当てない）。
 */
export function tagMatches(q: string, title: string | null, ids: string[], v: TagView): boolean {
  const s = norm(q);
  if (!s) return true;
  const origin = s.match(/^(?:no\.?|#)?0*(\d{1,5})$/);
  if (origin) {
    if (v.origins.some((o) => o.replace(/^no\.0*/i, "") === origin[1])) return true;
    // 題名の「No.336」も、後ろに数字が続かない時だけ
    if (new RegExp(`no\\.?0*${origin[1]}(?!\\d)`).test(norm(title || ""))) return true;
    if (!/^[0-9a-f]{6,}$/.test(s)) return false;
  }
  const no = s.match(/^([a-z]{2})-?0*(\d+)$/);
  if (no) return v.nos.some((n) => n.slice(0, 2).toLowerCase() === no[1] && seqOf(n) === Number(no[2]));
  if (/^[0-9a-f-]{6,36}$/.test(s) && ids.some((id) => id.toLowerCase().startsWith(s))) return true;
  if (s === "保留" || s === "番号保留") return v.state === "hold";
  return norm(title || "").includes(s) || norm(tagText(v)).includes(s);
}

/**
 * 表の行の番号（#）。表ごとに、見えている順に1から振る。ページをまたぐ時は前のページの続きから（2ページ目は start=21 など）。
 * 物件の番号（KD-0076）とは別の物。
 */
export function rowNumbers<T>(rows: T[], start = 1): { n: number; row: T }[] {
  return rows.map((row, i) => ({ n: start + i, row }));
}

/**
 * 見出しの件数。total は元の表の件数（サーバーで数えた数）で、画面に出した行からは数えない。
 * 絞り込んだ時は「69 件中 3 件」。絞り込んでいないのに最後の番号と合わない時は、隠さずに「合いません」と出す。
 */
export function countLabel(shown: number, total: number | null, filtered: boolean): string {
  if (total == null) return `${shown} 件（全体の件数を読めませんでした）`;
  if (filtered) return `${total} 件中 ${shown} 件`;
  return shown === total ? `全 ${total} 件` : `全 ${total} 件（出せたのは ${shown} 件・合いません）`;
}

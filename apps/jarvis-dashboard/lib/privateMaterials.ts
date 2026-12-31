/**
 * 年の総括など、公開しない資料の台帳（アイテム788）。
 * 資料の中身と題名は Supabase の非公開バケット private-materials に置き、このリポには入れない。
 * 載せるのは Mac の scripts/private_materials_publish.py。読むのはサーバー（service_role）だけ。
 */
export const PRIVATE_MATERIALS_BUCKET = "private-materials";
/** PDF・画像を渡す署名付き URL の有効秒数。押すたびに作り直すので、ハブのリンク自体は切れない */
export const SIGNED_URL_SECONDS = 600;

export type MaterialFile = { key: string; type: string; size: number };
export type MaterialItem = { path: string; title: string; note?: string };
export type MaterialSection = {
  id: string;
  title: string;
  note?: string;
  /** 旧版など、ふだんは閉じておく区分 */
  collapsed?: boolean;
  items: MaterialItem[];
};
export type MaterialManifest = {
  title: string;
  note?: string;
  updated: string;
  sections: MaterialSection[];
  files: Record<string, MaterialFile>;
};

export function isYear(v: string): boolean {
  return /^20\d{2}$/.test(v);
}

export function manifestKey(year: string): string {
  return `${year}/manifest.json`;
}

/** URL の段を台帳の path に戻す。台帳に無いもの・壊れた文字は null */
export function findMaterial(
  files: Record<string, MaterialFile>,
  segments: string[],
): MaterialFile | null {
  let path: string;
  try {
    path = segments.map((s) => decodeURIComponent(s)).join("/").normalize("NFC");
  } catch {
    return null;
  }
  return Object.hasOwn(files, path) ? files[path] : null;
}

export function materialHref(year: string, path: string): string {
  return `/materials/year/${year}/${path.split("/").map(encodeURIComponent).join("/")}`;
}

/** PDF・画像は画面で開くのが普段の動き。名前を付けて保存する入口を別に出す */
export function needsSaveLink(path: string): boolean {
  return /\.(pdf|png)$/i.test(path);
}

/** 保存する時のファイル名。false は「画面で開く」。zip は開けないので、いつも保存にする */
export function saveName(segments: string[], save: boolean): string | false {
  const last = segments[segments.length - 1] || "";
  if (!save && !/\.zip$/i.test(last)) return false;
  return decodeURIComponent(last).normalize("NFC");
}

/**
 * 署名付き URL に保存名を付ける。storage-js の download に渡すと名前が二重に変換され、
 * 日本語が %E7… のまま保存されるので、ここで1回だけ変換する。
 */
export function withSaveName(signedUrl: string, name: string | false): string {
  return name ? `${signedUrl}&download=${encodeURIComponent(name)}` : signedUrl;
}

/** HTML は画面で組んで返す。それ以外（PDF・画像・zip）は署名付き URL へ送る */
export function isInlineHtml(f: MaterialFile): boolean {
  return f.type.startsWith("text/html");
}

/**
 * 資料の HTML はダッシュボードと同じドメインで開く。sandbox で別の出どころとして扱わせ、
 * 資料の中のスクリプトからログイン情報や API に触れないようにする。
 */
export const HTML_HEADERS: Record<string, string> = {
  "Content-Type": "text/html; charset=utf-8",
  "Cache-Control": "private, no-store",
  "Content-Security-Policy":
    "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
  "X-Robots-Tag": "noindex, nofollow",
  "Referrer-Policy": "no-referrer",
};

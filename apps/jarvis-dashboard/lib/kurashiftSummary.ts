/**
 * KURASHIFT の大家業の要約を読む（サーバー側だけ・読むだけ）。数の定義と星取の判定は KURASHIFT 側
 * （apps/trade-desk/lib/hoshitori.ts・hoshitoriSummary.ts）の1か所で、ここは形を受け取るだけ。
 *
 * 認証: KURASHIFT_SUMMARY_TOKEN をサーバーの環境変数から読み、Authorization ヘッダーで送る。
 * NEXT_PUBLIC_ を付けないので画面（ブラウザ）には出ない。この部品はサーバーコンポーネントからだけ呼ぶ。
 */
import { KURASHIFT_URL } from "@/lib/nav";

export type RowMark = "ok" | "check" | "pass" | "todo";
export type StarRow = {
  id: string;
  title: string;
  href: string;
  current: string;
  passed: boolean;
  lastAt: string | null;
  cells: { key: string; label: string; mark: RowMark; text: string; reason: string }[];
};
export type ReSummary = {
  generatedAt: string;
  counts: { active: number; waiting: number; overdue: number };
  latest: StarRow | null;
  top: StarRow[];
  allPath: string;
};

export type Loaded<T> = { ok: true; data: T } | { ok: false; error: string };

export async function fetchKurashift<T>(query = ""): Promise<Loaded<T>> {
  if (typeof window !== "undefined") return { ok: false, error: "サーバー側だけで読みます" };
  const token = process.env.KURASHIFT_SUMMARY_TOKEN;
  if (!token) return { ok: false, error: "KURASHIFT を読む鍵が未設定です" };
  try {
    const res = await fetch(`${KURASHIFT_URL}/api/re/summary${query}`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
    const body = (await res.json().catch(() => ({}))) as { error?: string };
    if (!res.ok) return { ok: false, error: body.error || `KURASHIFT の応答 ${res.status}` };
    return { ok: true, data: body as T };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

export const kurashiftHref = (path: string) => `${KURASHIFT_URL}${path}`;

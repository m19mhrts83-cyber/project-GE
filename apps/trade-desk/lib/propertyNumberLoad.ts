/**
 * 物件の番号の表を読むだけ（ミッション013・アイテム861）。サーバーの部品からだけ呼ぶ。
 * 番号の表（v_re_property_numbers・re_property_deal_links・re_property_aliases・re_property_holds）は service_role だけが読める。
 * 権限は開けず、ログインした人の画面の裏で、サーバー側だけの鍵（KURASHIFT_SUPABASE_SERVICE_ROLE_KEY）で select だけをする。
 * 書く呼び出しは持たない（tests/propertyNumberTags.test.mjs で確かめる）。鍵が無い・読めない時は null（画面は「番号を読めませんでした」）。
 */
import { cache } from "react";
import { createClient as createSupabase } from "@supabase/supabase-js";
import { buildTags, type PnAliasRow, type PnHoldRow, type PnLinkRow, type PnNumberRow } from "./propertyNumberTags";

export type PnLoaded = {
  tags: ReturnType<typeof buildTags>;
  /** 元の表の件数（サーバーで数えた数）。画面に出した行からは数えない */
  counts: { numbers: number | null; holds: number | null };
};

type Page = PromiseLike<{ data: unknown[] | null; error: { message: string } | null }>;
async function all<T>(query: (from: number, to: number) => Page): Promise<T[]> {
  const out: T[] = [];
  for (let from = 0; ; from += 1000) {
    const { data, error } = await query(from, from + 999);
    if (error) throw new Error(error.message);
    out.push(...((data || []) as T[]));
    if (!data || data.length < 1000) return out;
  }
}

/** 1回の表示の中では1回だけ読む（星取表・動いている物件・引き出しが同じ物を使う）。 */
export const loadPropertyNumbers = cache(async (): Promise<PnLoaded | null> => {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.KURASHIFT_SUPABASE_SERVICE_ROLE_KEY;
  if (!url || !key) return null;
  const sb = createSupabase(url, key, { auth: { persistSession: false } });
  try {
    const [numbers, links, aliases, holds] = await Promise.all([
      all<PnNumberRow>((a, b) => sb.from("v_re_property_numbers").select("property_no,property_id").order("property_no").range(a, b)),
      all<PnLinkRow>((a, b) =>
        sb.from("re_property_deal_links").select("deal_id,property_id,link_kind").is("closed_at", null).eq("is_test", false).order("id").range(a, b)
      ),
      all<PnAliasRow>((a, b) => sb.from("re_property_aliases").select("deal_id,kind,value").eq("kind", "kamiooya").order("id").range(a, b)),
      all<PnHoldRow>((a, b) => sb.from("re_property_holds").select("deal_id,reason,resend_hold").order("deal_id").range(a, b)),
    ]);
    const [nc, hc] = await Promise.all([
      sb.from("v_re_property_numbers").select("property_no", { count: "exact", head: true }),
      sb.from("re_property_holds").select("deal_id", { count: "exact", head: true }),
    ]);
    return {
      tags: buildTags({ numbers, links, aliases, holds }),
      counts: { numbers: nc.error ? null : nc.count ?? null, holds: hc.error ? null : hc.count ?? null },
    };
  } catch (e) {
    console.error("[property-numbers] 番号の表を読めませんでした:", e instanceof Error ? e.message : String(e));
    return null;
  }
});

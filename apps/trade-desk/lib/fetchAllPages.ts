/** Supabase（PostgREST）は1回に最大1000行しか返さない。.limit() を大きくしても切れるので、範囲を進めて全件読む。 */
export const PAGE_SIZE = 1000;

/**
 * pageQuery には「重複しない並び順」（id など）を必ず付ける。並びが揺れると行が抜ける・重なる。
 * 途中で失敗したら例外にする（途中までの行を全件に見せない）。
 */
export async function fetchAllPages<T>(
  pageQuery: (
    from: number,
    to: number
  ) => PromiseLike<{ data: T[] | null; error: { message: string } | null }>
): Promise<T[]> {
  const all: T[] = [];
  for (let from = 0; from < 200_000; from += PAGE_SIZE) {
    const { data, error } = await pageQuery(from, from + PAGE_SIZE - 1);
    if (error) throw new Error(error.message);
    const rows = data ?? [];
    all.push(...rows);
    if (rows.length < PAGE_SIZE) break;
  }
  return all;
}

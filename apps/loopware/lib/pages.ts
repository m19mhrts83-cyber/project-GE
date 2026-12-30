/** 上限で黙って打ち切らないよう、ページを最後まで読む。fetchPage は from〜to（両端を含む）を返す */
export async function readAllPages<T>(fetchPage: (from: number, to: number) => Promise<T[]>, size = 100): Promise<T[]> {
  const out: T[] = [];
  for (let from = 0; ; from += size) {
    const page = await fetchPage(from, from + size - 1);
    out.push(...page);
    if (page.length < size) return out;
  }
}

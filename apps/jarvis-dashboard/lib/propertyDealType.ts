/**
 * 判断ページの「取引態様」の欄（114 の調べ・アイテム481）。
 * 12/24 松野さん「元付との調整のほうが確度高い」: 売主・専任・専属専任は「元付（確度高）」、
 * 一般・仲介は「元付を探す」。未記載は何を見て取れなかったかを出す。
 * 114 の調べ（gate_precheck.view）に deal_type が無い古い行は欄を出さない（null）。
 */
const MARK: Record<string, string> = {
  売主: "元付（確度高）",
  専任媒介: "元付（確度高）",
  専属専任媒介: "元付（確度高）",
  一般媒介: "元付を探す",
  "仲介（区分不明）": "元付を探す",
};

const strip = (s: unknown): string =>
  String(s ?? "")
    .replace(/<[^>]*>/g, " ")
    .replace(/\s+/g, " ")
    .trim();

export function dealTypeCell(pv: Record<string, unknown>): string | null {
  const v = strip(pv.deal_type);
  if (!v) return null;
  if (v === "未記載") {
    const note = strip(pv.deal_type_note);
    return note ? `未記載（${note}）` : "未記載";
  }
  const mark = strip(pv.deal_type_mark) || MARK[v] || "";
  const src = strip(pv.deal_type_source);
  return `${v}${mark ? ` → ${mark}` : ""}${src ? `〔${src}〕` : ""}`;
}

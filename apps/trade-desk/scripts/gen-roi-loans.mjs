// 非公開の借入データ（config/roi_loans.private.json）から lib/roiLoans.generated.ts を作る。
// どちらも ignore 済みで公開リポに入れない。値はログに出さない。
// ファイルが無い環境（PR の確認など）は空で作る。本番のデプロイと保存を伴う実行は
// ROI_LOANS_REQUIRED=1 にして、読めなければ止める。
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const source = join(root, "config", "roi_loans.private.json");
const output = join(root, "lib", "roiLoans.generated.ts");
const required = process.env.ROI_LOANS_REQUIRED === "1";
const NUMBER_FIELDS = ["loan", "monthlyPayBuy", "monthlyPayNow"];
const TEXT_FIELDS = ["acquireCostNote", "actualNote"];

function stop(message) {
  console.error(`gen-roi-loans: ${message}`);
  process.exit(1);
}

let assets = {};
if (existsSync(source)) {
  let data;
  try {
    data = JSON.parse(readFileSync(source, "utf8"));
  } catch {
    // 例外の本文には中身が入るので出さない
    stop("config/roi_loans.private.json を JSON として読めません");
  }
  if (data?.version !== 1 || typeof data.assets !== "object" || !data.assets) {
    stop("config/roi_loans.private.json の形が違います（version 1 と assets が必要）");
  }
  for (const [id, row] of Object.entries(data.assets)) {
    const ok =
      NUMBER_FIELDS.every((k) => row?.[k] === null || Number.isFinite(row?.[k])) &&
      TEXT_FIELDS.every((k) => typeof row?.[k] === "string");
    if (!ok) stop(`${id} の項目が欠けているか型が違います`);
    assets[id] = Object.fromEntries([...NUMBER_FIELDS, ...TEXT_FIELDS].map((k) => [k, row[k]]));
  }
}
if (required && Object.keys(assets).length === 0) {
  stop("借入データがありません（非公開リポの apps/trade-desk/config/roi_loans.private.json）");
}

writeFileSync(
  output,
  `// 自動生成（scripts/gen-roi-loans.mjs）。編集しない・コミットしない。
import type { RoiLoanFields } from "./roiAssets";

export const ROI_LOANS: Record<string, RoiLoanFields> = ${JSON.stringify(assets, null, 2)};
`,
);
console.log(`gen-roi-loans: ${Object.keys(assets).length} 件`);

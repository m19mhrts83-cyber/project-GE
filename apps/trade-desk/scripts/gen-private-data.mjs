// 非公開の設定（config/*.private.json）から lib/*.generated.ts を作る。
// どちらも ignore 済みで公開リポに入れない。値はログに出さない。
// ファイルが無い環境（PR の確認など）は空で作る。本番のデプロイと保存を伴う実行は
// PRIVATE_DATA_REQUIRED=1 にして、読めなければ止める。
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const required = process.env.PRIVATE_DATA_REQUIRED === "1";

function stop(message) {
  console.error(`gen-private-data: ${message}`);
  process.exit(1);
}

/** config/<name> を読む。無ければ null。形が違えば止める */
function load(name) {
  const file = join(root, "config", name);
  if (!existsSync(file)) return null;
  let data;
  try {
    data = JSON.parse(readFileSync(file, "utf8"));
  } catch {
    // 例外の本文には中身が入るので出さない
    stop(`config/${name} を JSON として読めません`);
  }
  if (data?.version !== 1) stop(`config/${name} の形が違います（version 1 が必要）`);
  return data;
}

function emit(name, header, body) {
  writeFileSync(
    join(root, "lib", name),
    `// 自動生成（scripts/gen-private-data.mjs）。編集しない・コミットしない。\n${header}\n\n${body}\n`,
  );
}

// ---- 借入・返済
const NUMBER_FIELDS = ["loan", "monthlyPayBuy", "monthlyPayNow"];
const TEXT_FIELDS = ["acquireCostNote", "actualNote"];
const loans = {};
const loanData = load("roi_loans.private.json");
if (loanData) {
  if (typeof loanData.assets !== "object" || !loanData.assets) {
    stop("config/roi_loans.private.json に assets がありません");
  }
  for (const [id, row] of Object.entries(loanData.assets)) {
    const ok =
      NUMBER_FIELDS.every((k) => row?.[k] === null || Number.isFinite(row?.[k])) &&
      TEXT_FIELDS.every((k) => typeof row?.[k] === "string");
    if (!ok) stop(`借入データ ${id} の項目が欠けているか型が違います`);
    loans[id] = Object.fromEntries([...NUMBER_FIELDS, ...TEXT_FIELDS].map((k) => [k, row[k]]));
  }
}

// ---- 送金レール
let rails = [];
const railData = load("transfer_rails.private.json");
if (railData) {
  if (!Array.isArray(railData.rails)) stop("config/transfer_rails.private.json に rails がありません");
  for (const row of railData.rails) {
    const ok =
      ["id", "label", "from_account_id", "to_account_id", "otp_channel", "status"].every(
        (k) => typeof row?.[k] === "string",
      ) &&
      Number.isFinite(row?.amount_jpy) &&
      Number.isFinite(row?.order);
    if (!ok) stop(`送金レール ${row?.id ?? "(id なし)"} の項目が欠けているか型が違います`);
  }
  rails = railData.rails;
}

// ---- 月次 BS（事業の口座の対応・土地の路線価）。無くても止めない（画面に「未登録」と出す）
const BS_UNITS = ["corporate", "personal_re", "personal_ai"];
let bsAccounts = [];
let bsLand = [];
const bsData = load("mq_bs.private.json");
if (bsData) {
  bsAccounts = bsData.cashAccounts ?? [];
  bsLand = bsData.landReferences ?? [];
  if (!Array.isArray(bsAccounts) || !Array.isArray(bsLand)) stop("config/mq_bs.private.json の形が違います");
  for (const row of bsAccounts) {
    const ok = ["id", "label", "match"].every((k) => typeof row?.[k] === "string" && row[k]) && BS_UNITS.includes(row?.unit);
    if (!ok) stop("config/mq_bs.private.json の cashAccounts に欠けか型違いがあります");
  }
  for (const row of bsLand) {
    const ok =
      ["propertyId", "year"].every((k) => typeof row?.[k] === "string") &&
      ["rosenkaPerM2", "landM2"].every((k) => Number.isFinite(row?.[k]));
    if (!ok) stop("config/mq_bs.private.json の landReferences に欠けか型違いがあります");
  }
}

if (required && Object.keys(loans).length === 0) {
  stop("借入データがありません（非公開リポの apps/trade-desk/config/roi_loans.private.json）");
}
if (required && rails.length === 0) {
  stop("送金レールがありません（非公開リポの apps/trade-desk/config/transfer_rails.private.json）");
}

emit(
  "roiLoans.generated.ts",
  'import type { RoiLoanFields } from "./roiAssets";',
  `export const ROI_LOANS: Record<string, RoiLoanFields> = ${JSON.stringify(loans, null, 2)};`,
);
emit(
  "transferRails.generated.ts",
  'import type { TransferRail } from "./cardSettlementBuffer";',
  `export const TRANSFER_RAILS: TransferRail[] = ${JSON.stringify(rails, null, 2)};`,
);
emit(
  "mqBsPrivate.generated.ts",
  'import type { BsCashAccount, LandReference } from "./mqMonthlyBs";',
  `export const BS_CASH_ACCOUNTS: BsCashAccount[] = ${JSON.stringify(bsAccounts, null, 2)};\n` +
    `export const LAND_REFERENCES: LandReference[] = ${JSON.stringify(bsLand, null, 2)};`,
);
console.log(
  `gen-private-data: 借入 ${Object.keys(loans).length} 件 / 送金レール ${rails.length} 件 / 事業の口座 ${bsAccounts.length} 件 / 路線価 ${bsLand.length} 件`,
);

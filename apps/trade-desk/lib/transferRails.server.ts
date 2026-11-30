/**
 * 送金レールの既定値。サーバー側だけで使う（"use client" のファイルから import しない。
 * import すると金額が画面用の静的ファイルに入る）。
 */
import type { TransferRail } from "./cardSettlementBuffer";
import { TRANSFER_RAILS } from "./transferRails.generated";

export function buildDefaultTransferRails(): TransferRail[] {
  return TRANSFER_RAILS.map((r) => ({ ...r }));
}

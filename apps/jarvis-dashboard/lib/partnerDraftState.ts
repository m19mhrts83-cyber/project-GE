import { isCourtesyOnly } from "./courtesyMail.ts";

export function partnerCloudAvailable(status: string, createdAt: string, macAlive: boolean, now = Date.now()) {
  return !macAlive || status === "error" || now - Date.parse(createdAt) > 120_000;
}
export function shouldStartPartnerDraft(lane: string | null | undefined, status: string, original: string, draft: string) {
  return lane === "partner" && status === "pending" && !!original.trim() && !draft.trim() && !isCourtesyOnly(original);
}
export function preservePartnerDraft(current: string, candidate: string) {
  return current.trim() ? current : candidate;
}

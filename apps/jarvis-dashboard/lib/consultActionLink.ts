/**
 * 相談チャンネルの古い Yes/No リンク（GET /api/slack/consult-action?deal_id=&action=&token=）の扱い。アイテム400。
 *
 * 原則: GET と HEAD は状態を変えない（/api/g/y|n と同じ。lib/gateShortLink.ts が手本）。
 *   - GET → 共有トークンを確かめ、判断材料と「Yes で確定」「No で確定」のボタン（POST フォーム）を返すだけ。
 *   - ボタンの送り先は /api/g/y|n/{deal_id}。その場で署名（期限つき）を付け直すので、
 *     確定は POST で署名・期限・User-Agent を確かめてから（handleGateShortLink）。
 *   - 共有トークンだけ（期限なし）では、どの方法でも確定しない。
 * Slack のリンク展開や先読み（Slackbot-LinkExpanding など）は GET/HEAD で開くので、確定しない。
 *
 * ここには applyGate を渡さない（GET から確定する道を型の上でも作らない）。
 */

import type { GateShortAction, GateShortTokens } from "./gateShortLink.ts";

export type ConsultActionLinkDeps<Deal, Ev> = {
  tokenOk: (token: string | null | undefined) => boolean;
  sign: (dealId: string, kind: GateShortAction) => string;
  fetchDeal: (dealId: string) => Promise<Deal | null>;
  fetchEvents: (dealId: string) => Promise<Ev[]>;
};

export type ConsultActionLinkRequest = {
  dealId: string | null | undefined;
  action: GateShortAction | null;
  token: string | null | undefined;
};

export type ConsultActionLinkOutcome<Deal, Ev> =
  | { type: "error"; title: string; body: string; status: number }
  | { type: "detail"; deal: Deal; events: Ev[]; tokens: GateShortTokens; pending: GateShortAction };

const DEAL_ID_RE = /^[0-9a-f-]{36}$/i;

export async function handleConsultActionGet<Deal, Ev>(
  req: ConsultActionLinkRequest,
  deps: ConsultActionLinkDeps<Deal, Ev>,
): Promise<ConsultActionLinkOutcome<Deal, Ev>> {
  const dealId = String(req.dealId || "").trim();
  if (!dealId || !req.action) {
    return { type: "error", title: "エラー", body: "deal_id と action=yes|no が必要です", status: 400 };
  }
  if (!DEAL_ID_RE.test(dealId)) {
    return { type: "error", title: "エラー", body: "deal_id が不正です", status: 400 };
  }
  if (!deps.tokenOk(req.token)) {
    return {
      type: "error",
      title: "認証エラー",
      body: "token が無効です。PROPERTY_GATE_ACTION_TOKEN を確認してください。",
      status: 401,
    };
  }
  const yes = deps.sign(dealId, "yes");
  const no = deps.sign(dealId, "no");
  if (!yes || !no) {
    // 署名の鍵が無いと確定ボタンが必ず失敗する。画面を出さずに止める。
    return { type: "error", title: "エラー", body: "署名の鍵が未設定です", status: 503 };
  }
  const deal = await deps.fetchDeal(dealId);
  if (!deal) return { type: "error", title: "エラー", body: "案件が見つかりません", status: 404 };
  const events = await deps.fetchEvents(dealId);
  return { type: "detail", deal, events, tokens: { yes, no }, pending: req.action };
}

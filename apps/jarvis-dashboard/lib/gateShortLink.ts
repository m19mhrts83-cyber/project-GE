/**
 * 物件ゲートの短縮リンク（/api/g/{y|n|d}/{deal_id}?s=）の振り分け。アイテム391。
 *
 * 原則: GET と HEAD は状態を変えない。
 *   - GET y|n → 判断材料と「Yes で確定」「No で確定」のボタン（POST フォーム）の確認画面。
 *   - POST y|n → 署名・期限を確かめてから、ここで初めて applyGate を呼ぶ。
 *   - GET d → 判断材料表（ボタンは同じく POST フォーム）。
 * Slack のリンク展開や先読み（Slackbot-LinkExpanding など）は GET/HEAD で開くので、確定しない。
 * POST でも、リンク展開・クローラーらしい User-Agent は確定させない（念のため）。
 *
 * ルート（Next）や Supabase に依存しないよう、外の処理は deps で受け取る（テスト用）。
 */

export type GateShortAction = "yes" | "no";
export type GateShortKind = GateShortAction | "detail";
export type GateShortCheck = "ok" | "expired" | "bad";

export type GateShortApplyResult = { ok: boolean; message: string; job_id?: string };

export type GateShortLinkDeps<Deal, Ev> = {
  check: (dealId: string, kind: GateShortKind, sig: string | null | undefined) => GateShortCheck;
  sign: (dealId: string, kind: GateShortKind) => string;
  fetchDeal: (dealId: string) => Promise<Deal | null>;
  fetchEvents: (dealId: string) => Promise<Ev[]>;
  applyGate: (dealId: string, action: GateShortAction, source: string) => Promise<GateShortApplyResult>;
};

export type GateShortLinkRequest = {
  method: string;
  kind: string;
  id: string;
  sig: string | null | undefined;
  userAgent?: string | null;
};

/** POST の form ボタンに入れる署名（y と n で別の署名）。 */
export type GateShortTokens = { yes: string; no: string };

export type GateShortLinkOutcome<Deal, Ev> =
  | { type: "error"; title: string; body: string; status: number }
  | { type: "link_error"; check: "expired" | "bad" }
  | { type: "detail"; deal: Deal; events: Ev[]; tokens: GateShortTokens; pending?: GateShortAction }
  | { type: "applied"; action: GateShortAction; result: GateShortApplyResult };

/** 確定（POST）時に applyGate へ渡す経路名。GET 時代の slack_short_link と区別する。 */
export const GATE_SHORT_LINK_POST_SOURCE = "slack_short_link_post";

const DEAL_ID_RE = /^[0-9a-f-]{36}$/i;

/** リンク展開・先読み・クローラーらしい User-Agent。 */
const PREVIEW_BOT_RE =
  /slackbot|slack-imgproxy|linkexpand|facebookexternalhit|twitterbot|discordbot|telegrambot|linkedinbot|skypeuripreview|bingpreview|googlebot|applebot|embedly|iframely|preview|crawler|spider|bot\b|headless|curl\/|wget\/|python-requests|python-urllib|go-http-client|okhttp/i;

export function isLinkPreviewAgent(ua: string | null | undefined): boolean {
  const s = String(ua || "").trim();
  if (!s) return true; // User-Agent なしの POST は人のブラウザではない
  return PREVIEW_BOT_RE.test(s);
}

export function kindToGateShortAction(kind: string): GateShortAction | null {
  const k = String(kind || "").trim().toLowerCase();
  if (k === "y" || k === "yes") return "yes";
  if (k === "n" || k === "no") return "no";
  return null;
}

export async function handleGateShortLink<Deal, Ev>(
  req: GateShortLinkRequest,
  deps: GateShortLinkDeps<Deal, Ev>,
): Promise<GateShortLinkOutcome<Deal, Ev>> {
  const method = String(req.method || "").toUpperCase();
  const dealId = String(req.id || "").trim();
  const k = String(req.kind || "").trim().toLowerCase();

  if (!dealId || !DEAL_ID_RE.test(dealId)) {
    return { type: "error", title: "エラー", body: "deal_id が不正です", status: 400 };
  }

  const isDetail = k === "d";
  const action = isDetail ? null : kindToGateShortAction(k);
  if (!isDetail && !action) {
    return { type: "error", title: "エラー", body: "kind は y / n / d です", status: 400 };
  }
  const linkKind: GateShortKind = isDetail ? "detail" : (action as GateShortAction);

  // 署名・期限は GET でも POST でも必ず確かめる
  const check = deps.check(dealId, linkKind, req.sig);
  if (check !== "ok") return { type: "link_error", check };

  if (method === "POST") {
    if (!action) {
      return { type: "error", title: "エラー", body: "詳細リンクでは確定できません", status: 405 };
    }
    if (isLinkPreviewAgent(req.userAgent)) {
      return {
        type: "error",
        title: "確定していません",
        body: "ブラウザ以外からの送信なので確定しませんでした。\nブラウザで開き、ボタンを押してください。",
        status: 403,
      };
    }
    const result = await deps.applyGate(dealId, action, GATE_SHORT_LINK_POST_SOURCE);
    return { type: "applied", action, result };
  }

  if (method !== "GET") {
    return { type: "error", title: "エラー", body: "この方法では開けません", status: 405 };
  }

  // GET: 判断材料と確定ボタン（POST）だけ。ここでは何も書き換えない。
  const deal = await deps.fetchDeal(dealId);
  if (!deal) return { type: "error", title: "エラー", body: "案件が見つかりません", status: 404 };
  const events = await deps.fetchEvents(dealId);
  const sig = String(req.sig || "").trim();
  const tokens: GateShortTokens = {
    yes: action === "yes" ? sig : deps.sign(dealId, "yes"),
    no: action === "no" ? sig : deps.sign(dealId, "no"),
  };
  return action
    ? { type: "detail", deal, events, tokens, pending: action }
    : { type: "detail", deal, events, tokens };
}

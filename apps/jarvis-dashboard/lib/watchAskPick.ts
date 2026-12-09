/**
 * 判断 DM のボタン（Watch 用の番号の文＋iPhone 用のボタン・2026-12-09）。
 *
 * ボタンの URL: /api/g/wa/{ask_id}?b=<ボット番号>&i=<アイテム番号|test>&c=<1-4>&l=<選択の言葉>&s=<署名.期限>
 *   署名は窓口 wa（WATCH_ASK_ACTION_TOKEN、移行中は物件ゲートの鍵）で、
 *   `wa:{ask_id}:{b}:{i}:{c}:{l}` に期限を含めて付ける（scripts/watch_ask_post.py と同じ規則）。
 * 1 つの問い（ask_id）は最初に押された 1 つだけを受ける（二度押し・別のボタンは「もう受けています」）。
 */
import { checkLink, type LinkCheck } from "./actionKeys.ts";

export type WatchAskPick = {
  askId: string;
  bot: string;
  item: string;
  choice: number;
  label: string;
};

export const WATCH_ASK_TABLE = "watch_ask_picks";

const ID_RE = /^wa-[0-9a-f]{16}$/;
const CODE_RE = /^[0-9A-Za-z_-]{1,20}$/;

export function isAskId(id: string): boolean {
  return ID_RE.test(id);
}

export function signedMessage(p: WatchAskPick): string {
  return `wa:${p.askId}:${p.bot}:${p.item}:${p.choice}:${p.label}`;
}

/** URL の値から選択を組み立てる。形が合わなければ null。 */
export function parsePick(
  askId: string,
  get: (name: string) => string | null | undefined,
): WatchAskPick | null {
  const bot = String(get("b") ?? "").trim();
  const item = String(get("i") ?? "").trim();
  const cRaw = String(get("c") ?? "").trim();
  const label = String(get("l") ?? "").trim();
  if (!isAskId(askId) || !CODE_RE.test(bot) || !CODE_RE.test(item)) return null;
  if (!/^[1-4]$/.test(cRaw)) return null;
  const n = [...label].length;
  if (n < 1 || n > 40) return null;
  return { askId, bot, item, choice: Number(cRaw), label };
}

/** 署名と期限を確かめる。期限の無い古い形式は受けない。 */
export function pickLinkOk(
  p: WatchAskPick,
  token: string | null | undefined,
  nowMs: number = Date.now(),
  env: Record<string, string | undefined> = process.env,
): LinkCheck {
  const t = String(token ?? "").trim();
  if (!/^[0-9a-fA-F]{10}\.\d{9,11}$/.test(t)) return "bad";
  return checkLink("wa", signedMessage(p), t, nowMs, env);
}

function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] as string);
}

function shell(title: string, body: string, extraHead = ""): string {
  return `<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>${esc(title)}</title>${extraHead}
<style>
body{font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans",sans-serif;margin:0;padding:24px 16px;background:#f7f7f5;color:#222}
h1{font-size:22px;margin:0 0 12px}
.card{background:#fff;border-radius:12px;padding:16px;font-size:17px;line-height:1.6;white-space:pre-wrap}
button{font-size:18px;padding:14px 20px;border-radius:10px;border:0;background:#2f6fde;color:#fff;width:100%;margin-top:16px}
@media (prefers-color-scheme: dark){body{background:#151515;color:#eee}.card{background:#222}}
</style></head><body>${body}</body></html>`;
}

export function messagePage(title: string, body: string): string {
  return shell(title, `<h1>${esc(title)}</h1><div class="card">${esc(body)}</div>`);
}

export function receivedPage(label: string, already: boolean): string {
  return already
    ? messagePage("もう受けています", `受けました：${label}\n（この問いは最初の 1 回だけ受けます）`)
    : messagePage("受けました", `受けました：${label}`);
}

/**
 * GET で出すページ。開いただけでは記録せず、その場で POST を送る（リンク展開で記録しない）。
 * スクリプトが動かない時は［これで答える］を押す。
 */
export function confirmPage(p: WatchAskPick, action: string, token: string): string {
  const hidden = (k: string, v: string) => `<input type="hidden" name="${k}" value="${esc(v)}">`;
  const form = `<form id="f" method="post" action="${esc(action)}">${hidden("b", p.bot)}${hidden("i", p.item)}${hidden(
    "c",
    String(p.choice),
  )}${hidden("l", p.label)}${hidden("s", token)}<button type="submit">これで答える</button></form>`;
  return shell(
    "送っています",
    `<h1>送っています…</h1><div class="card">${esc(`${p.choice} ${p.label}`)}</div>${form}
<script>document.getElementById("f").submit();</script>`,
  );
}

export const PICK_LINK_ERROR: Record<Exclude<LinkCheck, "ok">, string> = {
  expired: "このボタンの期限が切れています。番号か言葉で DM に返信してください。",
  bad: "リンクが正しくありません（署名が合いません）。番号か言葉で DM に返信してください。",
};

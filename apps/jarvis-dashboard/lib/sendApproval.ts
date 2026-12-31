/**
 * 送信の承認ページ（アイテム709）。/send-approval/{id}?s=<署名>.<期限>
 *
 * Slack のカードの URL ボタンから開く → 送る中身を全部見せる → 松野さんが「送信する」を押す。
 * - 開くだけ（GET）では何も変わらない。押す（POST）だけが記録する。
 * - 見るには署名つきリンクとログインの両方が要る。押せるのは本人（owner）のログインだけ。
 *   ボット用アカウントにはボタンを出さず、DB（send_approval_press・トリガー）でも断る。
 * - 「押した」と「送った」は別。押した直後は「まだ送っていません」と出す（アイテム690 の未送信の再発防止）。
 *
 * ここは Next・Supabase に依存しない部分（検証・HTML・知らせの形）だけ。読み書きは route 側。
 * Python 側: scripts/send_approval.py（状態名・署名の文は同じ）
 */
import { checkLink, signLink, type LinkCheck } from "./actionKeys.ts";
import { esc } from "./reloginRequests.ts";

export type Viewer = "owner" | "bot" | "none";
export type ApprovalImage = { mime: string; b64: string; caption?: string };
/** メールの機械欄（アイテム835）。形は DB（send_approval_mail_error）が確かめる。Python 側: scripts/send_approval_mail.py */
export type MailFields = {
  from_account: string;
  from: string;
  to: string[];
  cc: string[];
  bcc: string[];
  subject: string;
  in_reply_to: string | null;
  references: string[];
  thread_id: string | null;
  triage_id: string | null;
  trial: boolean;
  attachments: { name: string; mime: string; size: number; sha256: string; source: string; ref: string }[];
};
/** 送信済みを読み戻した結果。承認の台帳と、デスクからその場で送った時（triage_items.payload.send_evidence）で同じ形 */
export type SendEvidence = {
  gmail_message_id: string;
  gmail_thread_id?: string;
  account: string;
  from?: string;
  to?: string[];
  message_id?: string;
  sent_at?: number;
  verified: boolean;
  via: string;
};
export type ApprovalRow = {
  id: string;
  item: string | null;
  requested_by: string;
  channel: string;
  title: string;
  destination: string;
  body: string;
  images: unknown;
  attention: string | null;
  thread_url: string | null;
  state: string;
  created_at: string;
  expires_at: string;
  pressed_at: string | null;
  notified_at: string | null;
  finished_at: string | null;
  result_note: string | null;
  case_key: string | null;
  version: number;
  mail: MailFields | null;
  content_hash: string | null;
  evidence: SendEvidence | null;
};
export const ROW_COLS =
  "case_key,version,mail,content_hash,evidence,id,item,requested_by,channel,title,destination,body,images,attention,thread_url,state,created_at,expires_at,pressed_at,notified_at,finished_at,result_note";

export const CHANNEL_LABEL: Record<string, string> = {
  form: "Web のフォーム",
  mail: "メール",
  chat: "チャット",
  other: "その他",
};

export function isApprovalId(id: string): boolean {
  return /^sa-[0-9a-f]{16}$/.test(id);
}

/** 署名と期限。期限の無い古い形は受けない。 */
export function approvalLinkCheck(
  id: string,
  token: string | null | undefined,
  nowMs: number = Date.now(),
  env: Record<string, string | undefined> = process.env,
): LinkCheck {
  const t = String(token ?? "").trim();
  if (!/^[0-9a-fA-F]{10}\.\d{9,11}$/.test(t)) return "bad";
  return checkLink("send", `sa:${id}:open`, t, nowMs, env);
}

/** 承認ページの URL（リンクの期限＝依頼の期限）。鍵が無い・期限切れなら空。Python 側: page_url */
export function approvalUrl(
  base: string,
  id: string,
  expiresAt: string,
  nowMs: number = Date.now(),
  env: Record<string, string | undefined> = process.env,
): string {
  if (!String(env.SEND_APPROVAL_ACTION_TOKEN || "").trim()) return ""; // 本番は予備の鍵を受けない
  const ttl = Math.floor(Date.parse(expiresAt) / 1000) - Math.floor(nowMs / 1000);
  if (!(ttl > 0)) return "";
  const token = signLink("send", `sa:${id}:open`, nowMs, env, ttl);
  return token ? `${base}/send-approval/${id}?s=${token}` : "";
}

/** 写真の形が正しい物だけ。1枚でも壊れていれば complete=false（その時はボタンを出さない）。 */
export function safeImages(raw: unknown): { images: ApprovalImage[]; complete: boolean } {
  if (!Array.isArray(raw)) return { images: [], complete: false };
  const images = raw.filter(
    (x): x is ApprovalImage =>
      !!x &&
      typeof x === "object" &&
      /^image\/(png|jpeg|webp)$/.test(String((x as ApprovalImage).mime)) &&
      /^[A-Za-z0-9+/]{16,}={0,2}$/.test(String((x as ApprovalImage).b64)),
  );
  return { images, complete: images.length === raw.length };
}

export function jst(iso: string | null | undefined): string {
  const t = Date.parse(String(iso ?? ""));
  if (!Number.isFinite(t)) return "—";
  return new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo",
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(t));
}

const FLASH: Record<string, string> = {
  not_owner: "松野さん本人のログインでないため、押せませんでした。何も記録していません。",
  already: "この依頼は、もう受けています。二重には記録していません。",
  expired: "期限が切れていたため、受けていません。送っていません。",
  superseded: "新しい版ができていたため、受けていません。この版は送りません。",
  stale: "画面の中身が最新と確かめられなかったため、受けていません。下の中身をもう一度見てから押してください。",
  error: "記録できませんでした。押した事になっていません。もう一度押してください。",
};
export function flashText(code: string | null | undefined): string {
  return Object.hasOwn(FLASH, String(code ?? "")) ? FLASH[String(code)] : "";
}

function shell(title: string, body: string): string {
  return `<!doctype html><html lang="ja"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<meta name="robots" content="noindex,nofollow"/>
<title>${esc(title)}</title>
<style>
:root{color-scheme:light dark}
body{font-family:system-ui,-apple-system,sans-serif;margin:0 auto;padding:20px 16px 48px;max-width:40rem;color:#111;background:#fff;line-height:1.6}
h1{font-size:1.2rem;margin:0 0 12px;line-height:1.4}h2{font-size:.95rem;margin:24px 0 6px}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:0}dt{color:#6b7280}dd{margin:0;overflow-wrap:anywhere}
.body{white-space:pre-wrap;overflow-wrap:anywhere;border:1px solid #d1d5db;border-radius:8px;padding:12px}
.note{white-space:pre-wrap;overflow-wrap:anywhere}.small{color:#6b7280;font-size:.88rem}
.state{border-radius:8px;padding:12px;margin:16px 0;background:#f3f4f6}.state strong{display:block;font-size:1.05rem}
.ok{background:#dcfce7}.warn{background:#fef3c7}.bad{background:#fee2e2}
figure{margin:0 0 12px}img{max-width:100%;border:1px solid #d1d5db;border-radius:8px}
button{display:block;width:100%;font-size:1.15rem;font-weight:600;padding:16px;border-radius:10px;border:0;background:#1d4ed8;color:#fff;margin:12px 0 8px}
button:disabled{background:#6b7280}code{overflow-wrap:anywhere}
@media (prefers-color-scheme:dark){body{color:#eee;background:#111}.body,img{border-color:#4b5563}.state{background:#1f2937}.ok{background:#14532d}.warn{background:#713f12}.bad{background:#7f1d1d}dt,.small{color:#9ca3af}}
</style></head><body>${body}</body></html>`;
}

function stateBox(cls: string, head: string, text: string): string {
  return `<div class="state ${cls}"><strong>${esc(head)}</strong>${esc(text)}</div>`;
}

/** 今の状態を1つの箱で。waiting の期限内は空（ボタンを出す）。 */
function stateHtml(row: ApprovalRow, nowMs: number): string {
  const note = row.result_note ? `（${row.result_note}）` : "";
  switch (row.state) {
    case "waiting":
      return Date.parse(row.expires_at) > nowMs
        ? ""
        : stateBox("warn", "期限切れです。送っていません", "送る時は、ボットに出し直しを頼んでください。");
    case "pressed":
      return stateBox(
        "warn",
        "押したことを受けました。送信はこれからです",
        `${jst(row.pressed_at)} に記録しました。${
          row.notified_at ? "大佐へ知らせました。" : "大佐への即時の知らせは未確認です（定時の見回りで拾います）。"
        }送り終わると、このページに「送りました」と出ます。`,
      );
    case "sending":
      return stateBox("warn", "いま送っています", "終わると、このページに結果が出ます。");
    case "sent":
      return stateBox(
        "ok",
        "送りました",
        `${jst(row.finished_at)}${note}${row.evidence?.gmail_message_id ? `　Gmail の id: ${row.evidence.gmail_message_id}` : ""}`,
      );
    case "superseded":
      return stateBox("warn", `この版（v${row.version}）は古くなりました。押せません`, "新しい版ができています。この版は送りません。");
    case "failed":
      return stateBox("bad", "送れませんでした", `相手には届いていません${note}`);
    case "unknown":
      return stateBox("bad", "送れたか確かめられていません", `自動では送り直しません${note}`);
    case "cancelled":
      return stateBox("", "取り消しました。送っていません", note);
    default:
      return stateBox("warn", "期限切れです。送っていません", "送る時は、ボットに出し直しを頼んでください。");
  }
}

function sizeText(n: number): string {
  return n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)}MB` : `${Math.max(1, Math.round(n / 1024))}KB`;
}

/** 実際に使う宛先・添付など。人が書いた文ではなく、送る時に使う欄をそのまま出す */
function mailHtml(row: ApprovalRow, m: MailFields): string {
  const line = (k: string, v: string) => `<dt>${k}</dt><dd>${v}</dd>`;
  const list = (a: string[]) => a.map(esc).join("<br/>");
  const files = m.attachments
    .map((a) => {
      const name = esc(a.name);
      const label =
        a.source === "drive" && /^[\w-]+$/.test(a.ref)
          ? `<a href="https://drive.google.com/file/d/${a.ref}/view" target="_blank" rel="noopener noreferrer">${name}</a>`
          : name;
      return `${label} <span class="small">${esc(sizeText(a.size))}・印 ${esc(a.sha256.slice(0, 12))}</span>`;
    })
    .join("<br/>");
  return [
    line("差出人", `${esc(m.from)}（${esc(m.from_account)}）`),
    line("宛先", list(m.to)),
    m.cc.length ? line("Cc", list(m.cc)) : "",
    m.bcc.length ? line("Bcc（控え）", list(m.bcc)) : "",
    line("件名", esc(m.subject)),
    line("返信", m.in_reply_to ? "元のメールへの返信として送ります" : "新しいメールとして送ります"),
    line("添付", files || "なし"),
    line("版", `v${row.version}${row.version > 1 ? "（前の版は押せません）" : ""}`),
    line("中身の印", `<code>${esc(String(row.content_hash || "").slice(0, 16))}</code>`),
  ].join("");
}

export function renderApprovalPage(
  row: ApprovalRow,
  ctx: { url: string; token: string; viewer: Viewer; flash?: string; nowMs: number; latestUrl?: string },
): string {
  const { images, complete } = safeImages(row.images);
  const status = stateHtml(row, ctx.nowMs);
  const open = row.state === "waiting" && !status;

  let action = "";
  if (open && !complete) {
    action = stateBox("bad", "写真が読めないため、押せません", "ボットに出し直しを頼んでください。何も送っていません。");
  } else if (open && ctx.viewer !== "owner") {
    action = stateBox("", "松野さん本人のログインでだけ押せます", "ボット用アカウントでは見るだけです。");
  } else if (open) {
    action = `<form method="post" action="${esc(`${ctx.url}?s=${encodeURIComponent(ctx.token)}`)}" onsubmit="var b=this.querySelector('button');b.disabled=true;b.textContent='受け付けています…'">
<input type="hidden" name="s" value="${esc(ctx.token)}"/><input type="hidden" name="h" value="${esc(row.content_hash || "")}"/><button type="submit">この内容で送信する</button></form>
<p class="small">押すと大佐に伝わり、担当が上の宛先へ送ります。<br/>送らない時は押さずに、Slack のスレッドにコメントしてください。期限は ${esc(jst(row.expires_at))} です。</p>`;
  }

  const figures = images
    .map(
      (im, i) =>
        `<figure><img alt="${esc(im.caption || `画面の写真 ${i + 1}`)}" src="data:${im.mime};base64,${im.b64}"/>${
          im.caption ? `<figcaption class="small">${esc(im.caption)}</figcaption>` : ""
        }</figure>`,
    )
    .join("");
  const thread =
    row.thread_url && /^https:\/\/[a-z0-9-]+\.slack\.com\//.test(row.thread_url)
      ? `<p><a href="${esc(row.thread_url)}">Slack のスレッドを開く</a></p>`
      : "";

  return shell(
    row.title,
    `<h1>${esc(row.title)}</h1>${ctx.flash ? stateBox("warn", ctx.flash, "") : ""}${row.mail?.trial ? stateBox("", "試しです", "自分のアドレスへだけ送ります。") : ""}${status}${
      row.state === "superseded" && ctx.latestUrl ? `<p><a href="${esc(ctx.latestUrl)}">最新の版を開く</a></p>` : ""
    }
<dl>${row.mail ? mailHtml(row, row.mail) : `<dt>宛先</dt><dd>${esc(row.destination)}</dd>`}<dt>送り方</dt><dd>${esc(CHANNEL_LABEL[row.channel] ?? row.channel)}</dd>
<dt>依頼</dt><dd>${esc(row.requested_by)}${row.item ? `・アイテム${esc(row.item)}` : ""}・${esc(jst(row.created_at))}</dd></dl>
<h2>送る内容（全文）</h2><div class="body">${esc(row.body)}</div>
${figures ? `<h2>画面の写真</h2>${figures}` : ""}
${row.attention ? `<h2>要点・注意（ボットのメモ。送る内容には入りません）</h2><div class="note">${esc(row.attention)}</div>` : ""}
${action}${thread}`,
  );
}

export function messagePage(title: string, body: string): string {
  return shell(title, `<h1>${esc(title)}</h1><p>${esc(body)}</p>`);
}

// ---------------------------------------------------------------- 大佐への知らせ

export const WEBHOOK_ENV = "SEND_APPROVAL_WEBHOOK_URL";
export type PressResult = { ok: boolean; reason?: string; id?: string; item?: string | null; requested_by?: string; pressed_at?: string };

/** 知らせの中身。宛先・本文・題は入れない（大佐は id で台帳を読む）。 */
export function webhookPayload(r: PressResult) {
  return {
    type: "send_approval.pressed",
    id: r.id ?? "",
    item: r.item ?? "",
    requested_by: r.requested_by ?? "",
    pressed_at: r.pressed_at ?? "",
  };
}

/** 届いたと確かめられた時だけ true。未設定・失敗でも例外は投げない（定時の見回りが拾う）。 */
export async function notifyPressed(
  r: PressResult,
  env: Record<string, string | undefined> = process.env,
  f: typeof fetch = fetch,
): Promise<boolean> {
  const url = String(env[WEBHOOK_ENV] || "").trim();
  if (!url.startsWith("https://")) return false;
  try {
    const res = await f(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(webhookPayload(r)),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(5000),
    });
    return res.ok;
  } catch {
    return false;
  }
}

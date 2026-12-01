/**
 * チャット（LINE／Chatwork／iMessage）の返信案を iPhone でコピーしやすくする部品（2026-12-02）。
 *
 * 背景: 返信案カードは見出し＋``` の section。iPhone の Slack で長押し→コピーすると
 * カード全体（見出し・``` つき）が丸ごとコピーされ、案の本文だけを選べなかった。
 * → 同じスレッドに「案の本文だけ」のプレーンなメッセージを別に出す（blocks なし・装飾なし）。
 *    長押し→「テキストをコピー」で本文がそのまま取れる。
 *
 * iMessage は、署名つきの https ページ（/api/g/sms/{id}）を経由して
 * `sms:<番号>&body=<案>` を開き、メッセージ app に本文入りで出す（送信は本人が押す）。
 * 番号は名簿 comm_parties.chat_ids.phones（連絡先一覧.yaml の phones が正本）。Slack には出さない。
 */

/** triage_items.payload に保存する「本文だけ」メッセージの場所（作り直し・見送りで消す） */
export type ChatDraftMsgRef = { channel: string; ts: string };

export const CHAT_DRAFT_MSG_KEY = "chat_draft_msg";

/** Slack の text に入れる時のエスケープ（& < > の3つだけ。表示とコピーは元の文字に戻る） */
export function slackEscape(s: string): string {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

/**
 * 「案の本文だけ」のメッセージ（chat.postMessage / chat.update の本体）。
 * blocks を付けない・mrkdwn を切る・リンク展開しない。見出しや絵文字は足さない。
 */
export function plainDraftMessage(draft: string): {
  text: string;
  mrkdwn: false;
  unfurl_links: false;
  unfurl_media: false;
} {
  return {
    text: slackEscape(String(draft || "").trim()).slice(0, 39000),
    mrkdwn: false,
    unfurl_links: false,
    unfurl_media: false,
  };
}

/** payload から保存済みの本文メッセージの場所を読む（無ければ null） */
export function chatDraftMsgRef(payload: unknown): ChatDraftMsgRef | null {
  const raw = (payload as Record<string, unknown> | null)?.[CHAT_DRAFT_MSG_KEY] as
    | { channel?: unknown; ts?: unknown }
    | undefined;
  const channel = String(raw?.channel || "").trim();
  const ts = String(raw?.ts || "").trim();
  return channel && ts ? { channel, ts } : null;
}

export function isImessageChannel(channelRaw: string | null | undefined): boolean {
  const s = String(channelRaw || "");
  return /iMessage/i.test(s) || /(^|[\s/（(])SMS([\s/）)]|$)/.test(s);
}

/** 名簿の chat_ids.phones から番号を取り出す（数字と先頭の + だけ。重複なし） */
export function phonesFromChatIds(chatIds: unknown): string[] {
  const c = (chatIds && typeof chatIds === "object" ? chatIds : {}) as Record<string, unknown>;
  const raw = c.phones;
  const list = Array.isArray(raw) ? raw : raw ? [raw] : [];
  const out: string[] = [];
  for (const v of list) {
    const s = String(v ?? "").trim();
    const plus = s.startsWith("+");
    const digits = s.replace(/\D/g, "");
    if (digits.length < 8 || digits.length > 15) continue;
    const phone = `${plus ? "+" : ""}${digits}`;
    if (!out.includes(phone)) out.push(phone);
  }
  return out;
}

/** iPhone のメッセージ app を本文入りで開く URL（iOS は `sms:番号&body=`） */
export function smsUrl(phone: string, body: string): string {
  return `sms:${phone}&body=${encodeURIComponent(String(body || "").trim())}`;
}

/** カードの案内文（本文メッセージはスレッドに別に出る前提） */
export function chatDraftHowTo(input: {
  channel: string;
  appText?: string | null;
  sms?: boolean;
  plainPosted?: boolean;
  /** ［📤 iMessageで送る］がある */
  imsend?: boolean;
}): string {
  const copy = input.plainPosted
    ? "スレッドの「案の本文」を長押し→「テキストをコピー」（本文だけ取れます。PC は選択）"
    : "案を選択してコピー";
  if (input.imsend) {
    return "「📤 iMessageで送る」→ 確認で「送信する」を押すと Mac のメッセージからこの案をそのまま送ります（1通ずつ）。直してから送る時は「iMessageで開く」→ 本文入りで開くので直して送信 → 「返信済みにする」";
  }
  if (input.sms) {
    return `「iMessageで開く」→ 本文入りでメッセージが開くので、宛先と文面を確かめて送信 → 「返信済みにする」（開けない時は ${copy}）`;
  }
  if (input.channel.startsWith("LINE")) {
    return `${copy} →「LINEで返信」でトーク一覧を開き、相手を選んで貼り付けて送信 → 「返信済みにする」`;
  }
  return `${copy} →「${input.appText || "アプリで返信"}」で開いて貼り付けて送信 → 「返信済みにする」`;
}

function esc(s: string): string {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * /api/g/sms/{id} のページ。番号が1つなら開いた時に sms: へ進む（Safari が確認を出す）。
 * どの場合も、本文のコピー用の欄とボタンを置く（メッセージ app が開けない時の予備）。
 */
export function smsPageHtml(input: { who: string; draft: string; phones: string[]; note?: string }): string {
  const draft = String(input.draft || "").trim();
  const links = input.phones.map((p) => ({ p, url: smsUrl(p, draft) }));
  const masked = (p: string) => (p.length > 4 ? `${"•".repeat(Math.max(0, p.length - 4))}${p.slice(-4)}` : p);
  const buttons = links
    .map(
      (l) =>
        `<a href="${esc(l.url)}" style="display:block;background:#16a34a;color:#fff;text-decoration:none;padding:0.9rem 1rem;border-radius:10px;font-weight:700;text-align:center;margin:0.5rem 0">メッセージで開く（${esc(masked(l.p))}）</a>`,
    )
    .join("\n");
  const auto =
    links.length === 1 && draft
      ? `<script>setTimeout(function(){location.href=${JSON.stringify(links[0].url).replace(/</g, "\\u003c")};},300);</script>`
      : "";
  const note = input.note ? `<p style="color:#b45309">${esc(input.note)}</p>` : "";
  return `<!doctype html><html lang="ja"><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<meta name="referrer" content="no-referrer"/>
<title>iMessageで返信</title>
<body style="font-family:system-ui;padding:1.25rem;max-width:36rem;margin:0 auto;color:#111;background:#fff">
<h1 style="font-size:1.15rem">iMessageで返信 — ${esc(input.who)}</h1>
${note}
${buttons}
<p style="color:#4b5563;font-size:0.9rem">送信はメッセージ app で本人が押します（ここでは送りません）。</p>
<label style="display:block;font-weight:600;margin-top:1rem">案の本文</label>
<textarea id="d" readonly rows="10" style="width:100%;box-sizing:border-box;font:inherit;padding:0.6rem;border:1px solid #d1d5db;border-radius:8px">${esc(draft)}</textarea>
<button type="button" id="c" style="margin-top:0.5rem;padding:0.6rem 1rem;border-radius:8px;border:1px solid #d1d5db;background:#f9fafb;font-weight:600">本文をコピー</button>
<script>document.getElementById("c").onclick=function(){var t=document.getElementById("d");t.select();(navigator.clipboard?navigator.clipboard.writeText(t.value):Promise.reject()).then(function(){document.getElementById("c").textContent="コピーしました";},function(){document.execCommand("copy");document.getElementById("c").textContent="コピーしました";});};</script>
${auto}
</body></html>`;
}

// ---------------------------------------------------------------- 段階2: Slack から iMessage を送る

/** ボタンの action_id（value は `ma:imsend:{id}`） */
export const MA_IMSEND_ACTION_ID = "mail_action_imsend";

/** 送信待ちが Mac に拾われないまま、この分を過ぎたら送らない（何時間も後に突然送らない） */
export const IMSEND_EXPIRE_MIN = 30;

/** 番号は末尾4桁だけ見せる */
export function maskHandle(p: string): string {
  const s = String(p || "");
  return s.length > 4 ? `${"•".repeat(Math.min(7, s.length - 4))}${s.slice(-4)}` : s;
}

/**
 * ［📤 iMessageで送る］。Slack の確認ダイアログに宛先（名前と番号の末尾）と文面を出し、
 * 「送信する」のタップを1通ごとの了承にする。
 */
export function imsendButton(input: { id: string; who: string; draft: string; handle: string }): Record<string, unknown> {
  const body = String(input.draft || "").trim();
  const preview = body.length > 240 ? `${body.slice(0, 240)}…` : body;
  return {
    type: "button",
    text: { type: "plain_text", text: "📤 iMessageで送る", emoji: true },
    action_id: MA_IMSEND_ACTION_ID,
    value: `ma:imsend:${input.id}`,
    confirm: {
      title: { type: "plain_text", text: "iMessageで送信" },
      text: {
        type: "plain_text",
        text: `${input.who.slice(0, 30)}（${maskHandle(input.handle)}）に、この文面をそのまま送ります。\n\n${preview}`.slice(0, 300),
      },
      confirm: { type: "plain_text", text: "送信する" },
      deny: { type: "plain_text", text: "やめる" },
    },
  };
}

/** 送信待ちに積んだ後のカード（Mac が送ったら「送信しました」に差し替わる） */
export function imsendQueuedBlocks(input: { who: string; handle: string; draft: string }): Array<Record<string, unknown>> {
  const body = String(input.draft || "").trim();
  return [
    {
      type: "section",
      text: {
        type: "mrkdwn",
        text: `⏳ *iMessage 送信待ち*（${input.who.slice(0, 40)}・${maskHandle(input.handle)}）\nMac のメッセージから送ります。送ったらこのカードが「送信しました」に変わります。\n>${body.slice(0, 600).replace(/\n/g, "\n>")}`.slice(0, 2900),
      },
    },
    {
      type: "context",
      elements: [
        {
          type: "mrkdwn",
          text: `${IMSEND_EXPIRE_MIN} 分たっても送られない時（Mac が止まっている等）は送らずに取りやめ、このカードでお知らせします。`,
        },
      ],
    },
  ];
}

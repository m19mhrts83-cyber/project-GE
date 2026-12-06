/**
 * 再ログイン「人に頼む口」の入力ページ（アイテム321 P2b）。
 *
 * Slack の知らせのボタン（署名つきリンク・窓口 relogin・短い期限）から開く。ログイン不要。
 * - 開くだけ（GET）では何も実行しない。［今やる］などは POST。
 * - 受けるのはログインのコードと画像文字だけ。パスワード・秘密の質問・送金コードの欄は作らない。
 * - 入れた値は answer 欄に一時だけ置く。Mac が読んだら消す。この層では値をログに出さない。
 * - Mac が応答しない時は何も始めず「Mac が応答しません」と出す（始まりかけの依頼は待ちに戻す）。
 *
 * 純粋関数（検証・状態遷移・HTML）だけをここに置き、Supabase の読み書きはルート側。
 * Python 側 scripts/jarvis_relogin_requests.py の状態名と同じ。
 */
import { checkLink, type LinkCheck } from "./actionKeys.ts";

export type ReloginAction = "open" | "later" | "manual";
export const INPUT_KINDS = ["captcha", "otp"] as const;
export const OPEN_STATES = ["waiting", "start_requested", "running", "awaiting_input", "input_received"] as const;
export const MAC_UNRESPONSIVE_SEC = 180;

export type ReloginRow = {
  id: string;
  site: string;
  label: string | null;
  kind: string;
  state: string;
  expires_at: string;
  prompt_image: string | null;
  prompt_hint: string | null;
  result: string | null;
  updated_at: string | null;
};

export const KIND_LABEL: Record<string, string> = {
  captcha: "画像の文字",
  otp: "ログインのコード",
  app_otp: "アプリのコード",
  missing_info: "ログイン情報が無い",
  locked: "ロックの確認",
  unknown_screen: "見たことのない画面",
  password_wrong: "パスワードが違う",
  decision: "判断",
};

export function parseAction(raw: string): ReloginAction | null {
  return raw === "open" || raw === "later" || raw === "manual" ? raw : null;
}

export function isRequestId(id: string): boolean {
  return /^rl-[0-9a-f]{16}$/.test(id);
}

/** 署名と期限を確かめる。期限の無い古い形式のリンクはここでは受けない。 */
export function linkOk(
  id: string,
  action: ReloginAction,
  token: string | null | undefined,
  nowMs: number = Date.now(),
  env: Record<string, string | undefined> = process.env,
): LinkCheck {
  const t = String(token ?? "").trim();
  if (!/^[0-9a-fA-F]{10}\.\d{9,11}$/.test(t)) return "bad";
  return checkLink("relogin", `rl:${id}:${action}`, t, nowMs, env);
}

export function isOpen(state: string): boolean {
  return (OPEN_STATES as readonly string[]).includes(state);
}

export function isInputKind(kind: string): boolean {
  return (INPUT_KINDS as readonly string[]).includes(kind);
}

/** 入力値を整える。形が合わなければ null（保存しない）。全角は半角にし、空白は除く。 */
export function cleanAnswer(kind: string, raw: string): string | null {
  const v = String(raw ?? "").normalize("NFKC").replace(/[\s　-]/g, "");
  if (kind === "otp") return /^\d{4,10}$/.test(v) ? v : null;
  if (kind === "captcha") return /^[A-Za-z0-9]{3,12}$/.test(v) ? v : null;
  return null;
}

export function safeImage(b64: string | null | undefined): string | null {
  const v = String(b64 ?? "");
  return /^[A-Za-z0-9+/=]{16,300000}$/.test(v) ? v : null;
}

export type Patch = Record<string, string | null>;
export type Transition = { from: readonly string[]; patch: Patch };

/** 動作ごとの「どの状態から・何に変えるか」。ルートは from を条件に更新する（競合しても二重に進まない）。 */
export function transition(
  op: "start" | "answer" | "later" | "manual" | "reset_unresponsive",
  nowIso: string,
  extra?: { answer?: string },
): Transition {
  switch (op) {
    case "start":
      return { from: ["waiting"], patch: { state: "start_requested", updated_at: nowIso } };
    case "answer":
      return {
        from: ["awaiting_input"],
        patch: { state: "input_received", answer: extra?.answer ?? null, answer_at: nowIso, updated_at: nowIso },
      };
    case "later":
      return { from: ["waiting"], patch: { state: "later", updated_at: nowIso } };
    case "manual":
      return {
        from: OPEN_STATES,
        patch: { state: "manual", prompt_image: null, answer: null, updated_at: nowIso },
      };
    case "reset_unresponsive":
      return { from: ["start_requested"], patch: { state: "waiting", updated_at: nowIso } };
  }
}

export function macUnresponsive(row: Pick<ReloginRow, "state" | "updated_at">, nowMs: number): boolean {
  if (row.state !== "start_requested" || !row.updated_at) return false;
  const t = Date.parse(row.updated_at);
  return Number.isFinite(t) && nowMs - t > MAC_UNRESPONSIVE_SEC * 1000;
}

export function esc(x: unknown): string {
  return String(x ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const FLASH: Record<string, string> = {
  bad_format: "形が合いません。もう一度入れてください。",
  too_late: "いまは入力できない状態です。画面が更新されます。",
  mac_unresponsive: "Mac が応答しません。何も始めていません。しばらくしてからもう一度押してください。",
};

export function flashText(code: string | null | undefined): string {
  return FLASH[String(code ?? "")] ?? "";
}

function shell(title: string, body: string, refresh = false): string {
  return `<!doctype html><html lang="ja"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<meta name="robots" content="noindex,nofollow"/>
${refresh ? '<meta http-equiv="refresh" content="3"/>' : ""}
<title>${esc(title)}</title>
<style>
body{font-family:system-ui,-apple-system,sans-serif;margin:0;padding:20px 16px 40px;max-width:30rem;margin-inline:auto;color:#111;background:#fff}
@media (prefers-color-scheme: dark){body{color:#eee;background:#111}input{background:#222;color:#eee;border-color:#555}.card{background:#1c1c1c}}
h1{font-size:1.15rem;margin:0 0 4px}.sub{color:#6b7280;font-size:.9rem;margin:0 0 16px}
.card{background:#f3f4f6;border-radius:12px;padding:14px;margin:12px 0}
.btn{display:block;width:100%;box-sizing:border-box;font-size:1.1rem;padding:14px;border-radius:12px;border:0;background:#1d4ed8;color:#fff;margin-top:10px}
.btn.alt{background:#6b7280}.btn.danger{background:#b91c1c}
input[type=text]{width:100%;box-sizing:border-box;font-size:1.6rem;letter-spacing:.15em;padding:12px;border:1px solid #9ca3af;border-radius:10px;text-align:center}
img.prompt{max-width:100%;background:#fff;border-radius:8px;padding:6px;border:1px solid #d1d5db}
.flash{color:#b91c1c;margin:8px 0}.ok{color:#065f46}.small{color:#6b7280;font-size:.85rem}
</style></head><body>${body}</body></html>`;
}

function head(row: ReloginRow): string {
  return `<h1>再ログインに1分ください</h1><p class="sub">${esc(row.label || row.site)}・${esc(KIND_LABEL[row.kind] ?? row.kind)}</p>`;
}

function form(url: string, token: string, intent: string, inner: string): string {
  return `<form method="post" action="${esc(url)}"><input type="hidden" name="s" value="${esc(token)}"/><input type="hidden" name="intent" value="${esc(intent)}"/>${inner}</form>`;
}

/** 状態に合わせた入力ページ。値（答え）は載せない。 */
export function renderOpenPage(row: ReloginRow, ctx: { url: string; token: string; flash?: string; nowMs: number }): string {
  const flash = ctx.flash ? `<p class="flash">${esc(ctx.flash)}</p>` : "";
  const t = `${row.label || row.site}`;
  if (!isOpen(row.state)) {
    const msg: Record<string, string> = {
      done: "通りました。これで終わりです。",
      failed: row.result === "limit" ? "今日の自動の試行は上限です。明日以降に、新しい知らせから。" : "うまくいきませんでした。もう一度は新しい知らせから。",
      later: "あとで、にしました。まとめの知らせにもう一度出ます。",
      manual: "このサイトは手動にしました。自動では触りません。",
      expired: "時間切れです。何も送っていません。",
      cancelled: "取り消されました。",
    };
    return shell(t, `${head(row)}<div class="card ${row.state === "done" ? "ok" : ""}">${esc(msg[row.state] ?? row.state)}</div><p class="small">このタブは閉じて大丈夫です。</p>`);
  }
  if (new Date(row.expires_at).getTime() < ctx.nowMs) {
    return shell(t, `${head(row)}<div class="card">時間切れです。何も送っていません。</div>`);
  }
  if (row.state === "waiting") {
    if (!isInputKind(row.kind)) {
      return shell(
        t,
        `${head(row)}<div class="card">${esc(KIND_LABEL[row.kind] ?? row.kind)}です。ここで入れるものはありません。工兵が設定を直します。<br/>自動で触らないようにするなら下を押してください。</div>${flash}` +
          `<p><a href="${esc(ctx.url.replace("/open/", "/manual/"))}">このサイトは手動にする</a></p>`,
      );
    }
    return shell(
      t,
      `${head(row)}<div class="card">${esc(KIND_LABEL[row.kind])}を入れるだけです。<br/><span class="small">押すと Mac がログインを始めます。パスワードは入れません。</span></div>${flash}` +
        form(ctx.url, ctx.token, "start", `<button class="btn" type="submit">今やる</button>`),
    );
  }
  if (row.state === "start_requested" || row.state === "running") {
    return shell(t, `${head(row)}<div class="card">Mac が始めています…<br/><span class="small">入力欄が出るまで、このままお待ちください（3秒ごとに更新）。</span></div>${flash}`, true);
  }
  if (row.state === "awaiting_input") {
    const img = row.kind === "captcha" ? safeImage(row.prompt_image) : null;
    const imgHtml = img ? `<p><img class="prompt" alt="画像の文字" src="data:image/png;base64,${img}"/></p>` : "";
    const hint = row.prompt_hint ? `<p class="small">${esc(row.prompt_hint)}</p>` : "";
    const input =
      row.kind === "otp"
        ? `<input type="text" name="answer" inputmode="numeric" autocomplete="one-time-code" autofocus maxlength="12" required/>`
        : `<input type="text" name="answer" autocapitalize="off" autocomplete="off" autocorrect="off" spellcheck="false" autofocus maxlength="14" required/>`;
    return shell(
      t,
      `${head(row)}${flash}<div class="card">${imgHtml}${hint}${form(ctx.url, ctx.token, "answer", `${input}<button class="btn" type="submit">送る</button>`)}</div>` +
        `<p class="small">ここに入れるのは${row.kind === "otp" ? "SMS・メールのコード" : "画像の文字"}だけです。パスワードは入れないでください。</p>`,
    );
  }
  // input_received
  return shell(t, `${head(row)}<div class="card">受け取りました。Mac が入れています…</div>${flash}`, true);
}

export function renderConfirmPage(row: ReloginRow, op: "later" | "manual", ctx: { url: string; token: string }): string {
  const t = `${row.label || row.site}`;
  const msg =
    op === "later"
      ? "あとで、にします。何も始めません。まとめの知らせにもう一度出ます。"
      : "このサイトは手動にします。自動では触らなくなります。（戻すには工兵に頼んでください）";
  if (!isOpen(row.state)) {
    return shell(t, `${head(row)}<div class="card">この依頼はもう閉じています（${esc(row.state)}）。</div>`);
  }
  return shell(
    t,
    `${head(row)}<div class="card">${esc(msg)}</div>` +
      form(ctx.url, ctx.token, "confirm", `<button class="btn ${op === "manual" ? "danger" : "alt"}" type="submit">${op === "later" ? "あとでにする" : "手動にする"}</button>`),
  );
}

export function errorPage(title: string, body: string): string {
  return shell(title, `<h1>${esc(title)}</h1><div class="card">${esc(body)}</div>`);
}

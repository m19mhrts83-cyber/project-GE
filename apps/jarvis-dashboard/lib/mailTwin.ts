/**
 * 取込の経路が違う同じメール（双子）の見分けと、片方を閉じた時の写し（116 メール要対応・アイテム660）。
 *
 * GHA の Gmail 取込（gmail_message_id あり）と Mac の 5.やり取り.md 取込（Gmail の id なし）は、
 * 同じメールでも id もハッシュも違う（ハッシュが同じ双子は DB トリガー 20261109_triage_items_twins が扱う）。
 *
 * Python の正本: scripts/jarvis_mail_twin.py（直すときは両方直す）。
 * 同じ答えになることは tests/fixtures/mailTwinCases.json を両方のテストで読んで確かめる。
 *
 * 同じメールとみなすのは、件名と受信の分が同じで、本文の先頭120字（空白を除く）が一致する時だけ。
 * 両方に Gmail の id があれば id で決める。迷う時は別のメール（閉じない）。
 * 戻し方: scripts/jarvis_mail_twin_reopen.py --by <閉じた行の id>
 */

export const TWIN_BODY_PREFIX = 120;
export const TWIN_BODY_MIN = 20;
const NO_SUBJECT = new Set(["(件名なし)", "(no subject)", "件名なし"]);
// Python 側の WS_CHARS と同じ集合（JS の \s と Python の str.split は少し違うので明示する）
const WS = "\\t\\n\\v\\f\\r \\x1c\\x1d\\x1e\\x1f\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff";
const WS_RUN = new RegExp(`[${WS}]+`, "g");
export const TWIN_SELECT = "id,status,kind,subject,received_at,original_body,gmail_message_id,payload";

export type TwinRow = {
  id?: string | null;
  status?: string | null;
  kind?: string | null;
  subject?: string | null;
  received_at?: string | null;
  original_body?: string | null;
  gmail_message_id?: string | null;
  payload?: unknown;
};

function strip(v: unknown): string {
  return String(v ?? "").replace(WS_RUN, " ").replace(/^ +| +$/g, "");
}

/** 文字数は Python と同じくコードポイントで数える（絵文字の分で先頭の範囲がずれないように） */
function chars(s: string): string[] {
  return Array.from(s);
}

export function twinSubject(row: TwinRow): string {
  const s = strip(row.subject).toLowerCase();
  return NO_SUBJECT.has(s) ? "" : s;
}

export function twinReceived(row: TwinRow): string {
  const r = chars(strip(row.received_at));
  return r.length >= 16 ? r.slice(0, 16).join("") : "";
}

export function twinBody(row: TwinRow): string {
  return String(row.original_body ?? "").replace(WS_RUN, "");
}

/** 戻した行（scripts/jarvis_mail_twin_reopen.py・人が「別のメール」とした行）は、もう双子として扱わない */
export function twinEligible(row: TwinRow): boolean {
  if (strip(row.kind || "mail").toLowerCase() !== "mail") return false;
  const pl = row.payload;
  if (pl && typeof pl === "object" && !Array.isArray(pl) && (pl as Record<string, unknown>).slack_ma_twin_reopened) {
    return false;
  }
  return Boolean(twinSubject(row) && twinReceived(row) && chars(twinBody(row)).length >= TWIN_BODY_MIN);
}

export function sameMailTwin(a: TwinRow, b: TwinRow): boolean {
  if (String(a.id ?? "") === String(b.id ?? "")) return false;
  if (!(twinEligible(a) && twinEligible(b))) return false;
  const ga = strip(a.gmail_message_id);
  const gb = strip(b.gmail_message_id);
  if (ga && gb) return ga === gb;
  if (twinSubject(a) !== twinSubject(b) || twinReceived(a) !== twinReceived(b)) return false;
  const ba = chars(twinBody(a));
  const bb = chars(twinBody(b));
  const n = Math.min(TWIN_BODY_PREFIX, ba.length, bb.length);
  return n >= TWIN_BODY_MIN && ba.slice(0, n).join("") === bb.slice(0, n).join("");
}

export function twinClosePayload(
  payload: unknown,
  opts: { by: string; action: string; status: string; source: string; at: string },
): Record<string, unknown> {
  const base =
    payload && typeof payload === "object" && !Array.isArray(payload)
      ? { ...(payload as Record<string, unknown>) }
      : {};
  // twin_synced_from: 双子へ写しただけの変化は判断ログに入れない印（DB トリガーと同じ意味）
  base.twin_synced_from = opts.by;
  // 戻す時の根拠。Mac の再取込でも消えないよう slack_ma_ で始める
  base.slack_ma_twin_closed = {
    by: opts.by,
    action: opts.action,
    status: opts.status,
    prev_status: "pending",
    at: opts.at,
    source: opts.source,
    rule: "same_mail_twin",
  };
  return base;
}

export type ClosedTwin = { id: string; digestChannel: string; digestTs: string };

/** supabase-js の必要な所だけ（テストで差し替える） */
type Sb = {
  from(table: string): any; // eslint-disable-line @typescript-eslint/no-explicit-any
};

/**
 * row（いま閉じた行）の pending の双子を同じ status にする。閉じた行（id と、その行のダイジェストの鍵）を返す。
 * もう状態が変わった行は触らない（update にも status=pending の条件）。失敗しても投げない。
 */
export async function closePendingTwins(
  sb: Sb,
  row: TwinRow,
  opts: { status: string; action: string; source: string; now?: string },
): Promise<ClosedTwin[]> {
  if (!twinEligible(row)) return [];
  const by = String(row.id ?? "");
  const at = opts.now || new Date().toISOString();
  const closed: ClosedTwin[] = [];
  let cands: TwinRow[] = [];
  try {
    const { data, error } = await sb
      .from("triage_items")
      .select(TWIN_SELECT)
      .eq("kind", "mail")
      .eq("received_at", String(row.received_at ?? ""))
      .eq("status", "pending")
      .limit(50);
    if (error) {
      console.error(`twin close skip by=${by}: ${error.message}`);
      return [];
    }
    cands = (data || []) as TwinRow[];
  } catch (e) {
    console.error(`twin close skip by=${by}: ${e instanceof Error ? e.message : String(e)}`);
    return [];
  }
  for (const t of cands) {
    const tid = String(t.id ?? "");
    if (String(t.status ?? "") !== "pending" || !sameMailTwin(row, t)) continue;
    const payload = twinClosePayload(t.payload, {
      by,
      action: opts.action,
      status: opts.status,
      source: opts.source,
      at,
    });
    try {
      const { data, error } = await sb
        .from("triage_items")
        .update({ status: opts.status, payload, updated_at: at })
        .eq("id", tid)
        .eq("status", "pending")
        .select("id");
      if (error) {
        console.error(`twin close fail id=${tid} by=${by}: ${error.message}`);
        continue;
      }
      if (data && data.length) {
        const pl = (t.payload && typeof t.payload === "object" ? t.payload : {}) as Record<string, unknown>;
        closed.push({
          id: tid,
          digestChannel: String(pl.slack_ma_digest_channel || ""),
          digestTs: String(pl.slack_ma_digest_ts || ""),
        });
      }
    } catch (e) {
      console.error(`twin close fail id=${tid} by=${by}: ${e instanceof Error ? e.message : String(e)}`);
    }
  }
  return closed;
}

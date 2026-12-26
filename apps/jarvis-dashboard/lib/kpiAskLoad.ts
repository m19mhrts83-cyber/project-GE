/**
 * KPI ボード 8枚目「質問」の読み込み（サーバー専用）。質問の台帳の正本を直接読む（この枚を開いた時だけ）。
 * どれか1つでも読めない・上限に届いた時は null（画面は「元なし」。0件と偽らない）。
 */
import type { SupabaseClient } from "@supabase/supabase-js";
import { ASK_OPEN, type AskInput, type AskRow } from "@/lib/kpiAsk";

const ROWS_MAX = 300;
const COLS = "id,theme,target,qtype,status,holder,question_summary,asked_at,answer_due_at,last_followup_at,next_followup_at,hold_until,is_test,updated_at";

export async function loadAsk(sb: SupabaseClient | null): Promise<AskInput | null> {
  if (!sb) return null;
  const [rows, keys, last, sends] = await Promise.all([
    sb.from("ask_ledger").select(COLS).in("status", ASK_OPEN).order("id", { ascending: true }).limit(ROWS_MAX),
    sb.from("ask_ledger_keys").select("kind,code,label").limit(1000),
    sb.from("ask_ledger").select("updated_at").order("updated_at", { ascending: false }).limit(1),
    sb.from("ask_ledger_sends").select("ask_id").in("status", ["sending", "unknown"]).order("id", { ascending: false }).limit(ROWS_MAX),
  ]);
  if (rows.error || keys.error || last.error || sends.error || rows.data.length >= ROWS_MAX || sends.data.length >= ROWS_MAX) return null;
  const open = new Set(sends.data.map((s) => Number(s.ask_id)));
  return {
    rows: (rows.data as Omit<AskRow, "send_open">[]).map((r) => ({ ...r, send_open: open.has(Number(r.id)) })),
    labels: Object.fromEntries(keys.data.map((k) => [`${k.kind}:${k.code}`, String(k.label)])),
    lastMoved: (last.data[0]?.updated_at as string | undefined) ?? null,
  };
}

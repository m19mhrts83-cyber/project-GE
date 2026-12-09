"use server";

/**
 * 音声入力の読み替え辞書（voice_corrections）の proposed を確かめる。
 * そう → confirmed / 違う → rejected / あとで → 変えない。どれも owner_decisions（surface=voice_correction）に1行残す。
 * 表の更新と判断ログは別々に成否を返す（片方だけ成功を「全部成功」と言わない）。行は消さない。
 */
import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { createServiceClient } from "@/lib/supabase/admin";
import { normalizeDecision } from "@/lib/decisionContract";
import { VOICE_VERDICT, isVoiceVerdict, type VoiceVerdict } from "@/lib/voiceCorrections";

export type VoiceJudgeResult =
  | { ok: true; updated: boolean; logged: boolean; duplicate: boolean }
  | { ok: false; error: string };

export async function judgeVoiceCorrection(id: number, verdict: VoiceVerdict, idemKey: string): Promise<VoiceJudgeResult> {
  const auth = await createClient();
  const {
    data: { user },
  } = await auth.auth.getUser();
  if (!user) return { ok: false, error: "ログインが切れています" };
  if (!isVoiceVerdict(verdict)) return { ok: false, error: "判断の種類が不正です" };
  if (!Number.isInteger(id) || id <= 0) return { ok: false, error: "行が不正です" };
  if (String(idemKey || "").length < 8) return { ok: false, error: "idemKey" };

  const sb = createServiceClient();
  if (!sb) return { ok: false, error: "Supabase が未設定です" };

  const { data: row, error: readErr } = await sb
    .from("voice_corrections")
    .select("id,wrong_text,correct_text,kind,status,source")
    .eq("id", id)
    .maybeSingle();
  if (readErr) return { ok: false, error: `読み込みに失敗: ${readErr.message}` };
  if (!row) return { ok: false, error: "行が見つかりません" };

  const v = VOICE_VERDICT[verdict];
  const n = normalizeDecision({
    surface: "voice_correction",
    action: v.action,
    source: "dashboard",
    targetType: "voice_correction",
    targetId: String(id),
    idemKey,
    subject: `${row.wrong_text} → ${row.correct_text}`.slice(0, 200),
    payload: {
      kind: row.kind,
      from_status: row.status,
      to_status: v.status || row.status,
      source_detail: "dashboard_home_voice",
      actor: user.id,
    },
  });
  if (!n.ok) return { ok: false, error: n.error };

  const { data: dup } = await sb
    .from("owner_decisions")
    .select("id")
    .eq("payload->>idem_key", n.idemKey)
    .limit(1)
    .maybeSingle();
  if (dup) return { ok: true, updated: false, logged: true, duplicate: true };

  let updated = false;
  if (v.status) {
    if (row.status !== "proposed") return { ok: false, error: `もう ${row.status} です（画面を更新してください）` };
    const now = new Date().toISOString();
    const { data: upd, error } = await sb
      .from("voice_corrections")
      .update({ status: v.status, confirmed_by: "matsuno", confirmed_at: now, updated_at: now })
      .eq("id", id)
      .eq("status", "proposed")
      .select("id");
    if (error) return { ok: false, error: `更新に失敗: ${error.message}` };
    updated = Boolean(upd && upd.length);
    if (!updated) return { ok: false, error: "ほかで先に確かめられました（画面を更新してください）" };
  }

  const { error: logErr } = await sb.from("owner_decisions").insert(n.row);
  const logged = !logErr || logErr.code === "23505";
  if (!logged) console.warn(`owner_decisions soft-fail: ${logErr?.message}`);
  revalidatePath("/");
  return { ok: true, updated, logged, duplicate: false };
}

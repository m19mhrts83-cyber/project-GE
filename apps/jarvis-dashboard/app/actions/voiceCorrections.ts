"use server";

/**
 * 音声入力の読み替え辞書（voice_corrections）の proposed を確かめる。
 * そう → confirmed / 印だけ → confirmed＋real_word / 違う → rejected / あとで → 変えない。どれも owner_decisions（surface=voice_correction）に1行残す。
 * 表の更新と判断ログは別々に成否を返す（片方だけ成功を「全部成功」と言わない）。行は消さない。
 */
import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { createServiceClient } from "@/lib/supabase/admin";
import { normalizeDecision } from "@/lib/decisionContract";
import { VOICE_REVIEW_HREF, VOICE_VERDICT, isVoiceVerdict, parseBatch, type VoiceBatchItem, type VoiceVerdict } from "@/lib/voiceCorrections";

export type VoiceJudgeResult =
  | { ok: true; updated: boolean; logged: boolean; duplicate: boolean }
  | { ok: false; error: string };

export type VoiceBatchResult =
  | { ok: true; done: number[]; failed: { id: number; error: string }[]; notLogged: number }
  | { ok: false; error: string };

async function currentUserId(): Promise<string | null> {
  const auth = await createClient();
  const {
    data: { user },
  } = await auth.auth.getUser();
  return user?.id ?? null;
}

function refreshPages() {
  for (const p of ["/", VOICE_REVIEW_HREF, "/kpi/all", "/kpi/boards"]) revalidatePath(p);
}

/** 1件ずつ（ホームのカード） */
export async function judgeVoiceCorrection(id: number, verdict: VoiceVerdict, idemKey: string): Promise<VoiceJudgeResult> {
  const actor = await currentUserId();
  if (!actor) return { ok: false, error: "ログインが切れています" };
  const r = await judgeOne(actor, id, verdict, idemKey, "dashboard_home_voice");
  if (r.ok) refreshPages();
  return r;
}

/** まとめて（/voice-corrections）。松野さんが選んだ行だけを1件ずつ書き、できた物とできなかった物を分けて返す */
export async function judgeVoiceCorrections(items: VoiceBatchItem[], batchKey: string): Promise<VoiceBatchResult> {
  const actor = await currentUserId();
  if (!actor) return { ok: false, error: "ログインが切れています" };
  const list = parseBatch(items);
  if (!list) return { ok: false, error: "答えの形が不正です" };
  if (String(batchKey || "").length < 8) return { ok: false, error: "batchKey" };
  const done: number[] = [];
  const failed: { id: number; error: string }[] = [];
  let notLogged = 0;
  const STEP = 5;
  for (let i = 0; i < list.length; i += STEP) {
    const part = list.slice(i, i + STEP);
    const res = await Promise.all(
      part.map((it) =>
        judgeOne(actor, it.id, it.verdict, `voice:${it.id}:${batchKey}`, "dashboard_voice_batch").catch(
          (): VoiceJudgeResult => ({ ok: false, error: "通信に失敗しました" }),
        ),
      ),
    );
    res.forEach((r, k) => {
      if (!r.ok) failed.push({ id: part[k].id, error: r.error });
      else {
        done.push(part[k].id);
        if (!r.logged) notLogged += 1;
      }
    });
  }
  refreshPages();
  return { ok: true, done, failed, notLogged };
}

async function judgeOne(actor: string, id: number, verdict: VoiceVerdict, idemKey: string, sourceDetail: string): Promise<VoiceJudgeResult> {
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
      ...(v.realWord ? { mark_only: true } : {}),
      source_detail: sourceDetail,
      actor,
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
      .update({ status: v.status, confirmed_by: "matsuno", confirmed_at: now, updated_at: now, ...(v.realWord ? { real_word: true } : {}) })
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
  return { ok: true, updated, logged, duplicate: false };
}

import Shell from "@/components/Shell";
import VoiceReviewForm from "@/components/voice/VoiceReviewForm";
import { createServiceClient } from "@/lib/supabase/admin";
import { KIND_LABEL, VOICE_BATCH_MAX, orderForReview, sourceLabel, type VoiceCorrectionRow } from "@/lib/voiceCorrections";

export const dynamic = "force-dynamic";
export const metadata = { title: "音声の読み替え｜Jarvis" };

/** voice_corrections の proposed を全件出し、まとめて答える（ログインは middleware）。読めない時は0件と言わない */
export default async function VoiceCorrectionsPage() {
  const sb = createServiceClient();
  const res = sb
    ? await sb
        .from("voice_corrections")
        .select("id,wrong_text,correct_text,kind,source,first_seen,hits,status,note,real_word", { count: "exact" })
        .eq("status", "proposed")
        .order("id")
        .limit(VOICE_BATCH_MAX)
    : null;
  const rows = orderForReview((res?.data || []) as VoiceCorrectionRow[]);
  const total = res?.count ?? rows.length;
  return (
    <Shell active="/kpi">
      <h1>音声の読み替え</h1>
      {!res || res.error ? (
        <p className="empty">読み込みに失敗しました（確認待ちが無いとは限りません）。</p>
      ) : !rows.length ? (
        <p className="empty">確認待ちはありません。</p>
      ) : (
        <>
          <p className="sub">
            確認待ち {total}件{total > rows.length ? `（先に ${rows.length}件を出しています）` : ""}。左が聞き違い、右が正しい語の推定です。
          </p>
          <VoiceReviewForm
            rows={rows.map((r) => ({
              id: r.id,
              wrong: r.wrong_text,
              correct: r.correct_text,
              realWord: Boolean(r.real_word),
              meta: [
                KIND_LABEL[r.kind] || r.kind,
                sourceLabel(r.source),
                r.hits ? `当たり ${r.hits}` : null,
                r.real_word ? "実在の語（「そう」でも印だけ）" : null,
                r.note || null,
              ]
                .filter(Boolean)
                .join("・"),
            }))}
          />
        </>
      )}
      <p className="meta">
        <a href="/kpi/all#kpi-voice_pending">← KPI へ</a>
      </p>
    </Shell>
  );
}

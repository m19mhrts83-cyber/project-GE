import { createServiceClient } from "@/lib/supabase/admin";
import VoiceCorrectionActions from "@/components/home/VoiceCorrectionActions";
import { KIND_LABEL, VOICE_REVIEW_HREF, orderForReview, sourceLabel, type VoiceCorrectionRow } from "@/lib/voiceCorrections";

const SHOW = 5;

/**
 * 音声の読み替え（ホーム）。voice_corrections の proposed を当たりの多い順に5件出し、
 * ［そう］［印だけ］［違う］［あとで］で確かめる（app/actions/voiceCorrections.ts）。0件の時は出さない。
 */
export default async function HomeVoiceCorrectionsBand() {
  const sb = createServiceClient();
  if (!sb) return null;
  const { data, error, count } = await sb
    .from("voice_corrections")
    .select("id,wrong_text,correct_text,kind,source,first_seen,hits,status,note,real_word", { count: "exact" })
    .eq("status", "proposed")
    .limit(200);
  if (error) {
    return (
      <article className="card level-warn" style={{ marginBottom: 16 }}>
        <header>
          <span className="lvl">読めない</span>
          <strong>音声の読み替え</strong>
        </header>
        <p className="sub">voice_corrections を読めませんでした（確かめ待ちが無いとは限りません）。</p>
      </article>
    );
  }
  const rows = orderForReview((data || []) as VoiceCorrectionRow[]);
  if (!rows.length) return null;
  const total = count ?? rows.length;
  return (
    <article className="card" style={{ marginBottom: 16 }}>
      <header>
        <span className="lvl">確かめ待ち {total}</span>
        <strong>音声の読み替え</strong>
        <span className="meta">そう＝次から自動で置き換え・印だけ＝普段も使う言葉・違う＝使わない</span>
      </header>
      <ul className="openchat-group-lines">
        {rows.slice(0, SHOW).map((r) => (
          <li key={r.id} style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", marginBottom: 6 }}>
            <span>
              「{r.wrong_text}」→「{r.correct_text}」
              <span className="sub">
                {" "}
                {KIND_LABEL[r.kind] || r.kind}・{sourceLabel(r.source)}
                {r.hits ? `・当たり ${r.hits}` : ""}
                {r.real_word ? "・実在の語（そうでも印だけ）" : ""}
                {r.note ? `・${r.note}` : ""}
              </span>
            </span>
            <VoiceCorrectionActions id={r.id} />
          </li>
        ))}
      </ul>
      <p className="sub">
        <a href={VOICE_REVIEW_HREF}>{total}件をまとめて答える →</a>
      </p>
    </article>
  );
}

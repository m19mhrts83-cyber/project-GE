import Shell from "@/components/Shell";
import { createClient } from "@/lib/supabase/server";
import { formatJstYmdHm } from "@/lib/formatJst";
import { ageText, parseAiUsage, viewRows } from "@/lib/aiUsage";
import {
  COMMAND_STATUS,
  SKYDIVE_STALE_MIN,
  heardText,
  jobStateLabel,
  parseSkydive,
  skydiveAgeMin,
  skydiveHeadline,
  type SkydiveCommand,
} from "@/lib/skydive";

export const dynamic = "force-dynamic";
export const metadata = { title: "スカイダイブ｜Jarvis" };

function Command({ c }: { c: SkydiveCommand }) {
  const st = COMMAND_STATUS[c.status];
  const auto = [
    c.only_in_app ? "スカイダイブが前面の時だけ" : c.only_in_app === false ? "どのアプリでも" : null,
    c.modified_at ? `設定の更新 ${formatJstYmdHm(c.modified_at)}` : null,
    heardText(c),
  ].filter(Boolean);
  return (
    <section className="billing-cursor-usage card">
      <header className="cursor-usage-head">
        <p className="cursor-usage-plan">「{c.name}」</p>
        <span className={`cursor-usage-badge tone-${st.tone}`}>{st.label}</span>
      </header>
      <p className="cursor-usage-verdict">
        ショートカット {c.shortcut || (c.expected_shortcut ? `${c.expected_shortcut}（予定・手入力）` : "なし")}
        {c.mismatch ? `。予定の ${c.expected_shortcut} と違います` : ""}
      </p>
      {auto.length > 0 && <p className="meta">自動：{auto.join("・")}</p>}
      <p className="meta">
        手入力：{c.purpose ? `${c.purpose}・` : ""}動作確認 {c.verified_on || "まだ"}
        {c.source ? `・出典 ${c.source}` : ""}
      </p>
    </section>
  );
}

export default async function SkydivePage() {
  const supabase = await createClient();
  const { data, error } = await supabase.from("sync_meta").select("key,value").in("key", ["skydive_now", "ai_usage_now"]);
  const value = (key: string) => (data || []).find((r) => r.key === key)?.value as string | undefined;
  const now = Date.now();
  const p = parseSkydive(value("skydive_now"));

  if (!p) {
    return (
      <Shell active="/skydive">
        <h1>スカイダイブ</h1>
        <p className="empty">
          {error ? "読み込みに失敗しました。" : "まだ値がありません。Mac の定時（約30分ごと）が写すと出ます。"}
        </p>
      </Shell>
    );
  }

  const age = skydiveAgeMin(p, now);
  const stale = age == null || age > SKYDIVE_STALE_MIN;
  const usage = parseAiUsage(value("ai_usage_now"));
  const codex = usage ? viewRows(usage, now).filter((r) => r.agent === "codex" && r.used_percent != null) : [];

  return (
    <Shell active="/skydive">
      <h1>スカイダイブ</h1>
      <p className="sub">
        ChatGPT が Mac の画面を見て、クリックと入力をする機能。最終更新 {formatJstYmdHm(p.generated_at)}（{ageText(age)}）
      </p>
      {stale && <p className="meta">値が古いので、いまの設定と違うことがあります。Mac が寝ていたか、写しに失敗しています。</p>}
      <p className="cursor-usage-verdict">{skydiveHeadline(p)}</p>
      {p.problems.map((x) => (
        <p key={x} className="meta">⚠️ {x}</p>
      ))}

      <h2>呼び出し方</h2>
      {p.voice_control_on === false && <p className="meta">Mac の音声コントロールがオフなので、声では呼び出せません。</p>}
      {p.commands.map((c) => (
        <Command key={c.name} c={c} />
      ))}

      <h2>これから頼む仕事（手入力）</h2>
      {p.planned_jobs.length === 0 && <p className="meta">ありません。</p>}
      {p.planned_jobs.map((j) => (
        <section key={j.title} className="billing-cursor-usage card">
          <header className="cursor-usage-head">
            <p className="cursor-usage-plan">{j.title}</p>
            <span className="cursor-usage-badge tone-info">{j.status}</span>
          </header>
          <p className="cursor-usage-verdict">{j.prompt ? `渡す言葉「${j.prompt}」` : "渡す言葉は未記入"}</p>
          <p className="meta">
            動作確認 {j.verified_on || "まだ"}
            {j.source ? `・出典 ${j.source}` : ""}
          </p>
        </section>
      ))}

      <h2>頼んだ仕事（自動）</h2>
      {!p.jobs ? (
        <p className="meta">記録を読めませんでした。0件という意味ではありません。</p>
      ) : (
        <>
          <p className="meta">
            アプリの記録から新しい順に {p.jobs.items.length}件{p.jobs.total > p.jobs.items.length ? `（全${p.jobs.total}件）` : ""}。
            ほかに、アプリが一覧から外した物が {p.jobs.dismissed}件。
          </p>
          {p.jobs.items.map((j, i) => (
            <section key={`${j.created_at}-${i}`} className="billing-cursor-usage card">
              <header className="cursor-usage-head">
                <p className="cursor-usage-plan">{j.title}</p>
                <span className="cursor-usage-badge tone-info">{jobStateLabel(j.state)}</span>
              </header>
              {j.prompt && <p className="cursor-usage-verdict">渡した言葉「{j.prompt}」</p>}
              {j.created_at && <p className="meta">頼んだ時刻 {formatJstYmdHm(j.created_at)}</p>}
            </section>
          ))}
        </>
      )}

      <h2>使う枠</h2>
      <section className="billing-cursor-usage card">
        <p className="cursor-usage-verdict">{p.quota?.text || "未記入"}</p>
        <p className="meta">
          自動：
          {codex.length
            ? codex.map((r) => `Codex ${r.label} ${Math.round(r.used_percent!)}%${r.resetPassed ? "（回復済みのはず）" : r.stale ? "（古い）" : ""}`).join("・")
            : "Codex の枠の値は読めない"}
          。詳しくは <a href="/ai-usage">AI 使用量</a>
        </p>
        {p.quota?.source && (
          <p className="meta">
            手入力：枠の説明。出典 {p.quota.url ? <a href={p.quota.url}>{p.quota.source}</a> : p.quota.source}
          </p>
        )}
      </section>

      <h2>この画面の値の出どころ</h2>
      <p className="meta">
        自動：Mac の音声コントロールの設定、スカイダイブの記録、アプリの設定
        {p.app ? `（版 ${p.app.version || "不明"}・考える深さ ${p.app.reasoning || "不明"}）` : ""}。
        Mac が起きている間、約30分ごとに写します。設定は読むだけで、変えません。
      </p>
      <p className="meta">
        手入力：<code>config/skydive_manual.json</code> の1ファイル（最終更新 {p.manual_updated_on || "不明"}）。動作確認の日もここに書きます。
      </p>
    </Shell>
  );
}

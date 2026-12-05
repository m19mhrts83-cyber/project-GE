import Link from "next/link";
import Shell from "@/components/Shell";
import CopyButton from "@/components/agent-team/builder/CopyButton";
import { getAgentBuilderInfo } from "@/lib/agentFlowData";
import "../../agent-builder.css";

/** この仕組み（AI 社員＋社員ビルダー）を自分の PC に入れるには。中身は profile の見本と聞き取りプロンプトの写し */
export default function AgentTeamSetupPage() {
  const info = getAgentBuilderInfo();
  const docBase = info.profile["repo.web_base"] || "";
  const hub = info.profile["paths.agent_hub"] || "docs/AIエージェントチーム";
  return (
    <Shell active="/agent-team">
      <div className="ab-scope">
      <p className="meta" style={{ marginBottom: 8 }}>
        <Link href="/agent-team">← AIエージェントチーム</Link>
      </p>
      <h1>この仕組みを自分の PC に入れるには</h1>
      <div className="ab-setup">
        <section className="card" style={{ marginBottom: 14 }}>
          <h2 style={{ fontSize: "1.05rem", marginTop: 0 }}>流れ（3つ）</h2>
          <ol>
            <li>
              下の「入れる物」をそろえる（最小は Git・AI のコーディング道具・Python の3つ。画面なしでも回ります）。
            </li>
            <li>
              「導入の聞き取りプロンプト」を AI のチャットに1つずつ貼り、最後に出る【設定】を <code>config/profile.yaml</code>{" "}
              として保存（Git に入れない）。
            </li>
            <li>
              社員の工程（<code>flow.json</code>）を会話で作り、社員詳細の「社員を作る」でプロンプトをコピーして AI に貼る。
            </li>
          </ol>
          <p className="meta">
            何を任せるか（最初の1体を決める所）は、先にいけともさんのハンズオンの配布プロンプトで済ませてください。ここは「自分の PC にどう入れるか」です。
            {docBase ? (
              <>
                {" "}
                手順の正本:{" "}
                <a href={`${docBase}/${hub}/社員ビルダー/README.md`} target="_blank" rel="noopener noreferrer" style={{ textDecoration: "underline" }}>
                  社員ビルダー/README.md
                </a>
              </>
            ) : null}
          </p>
        </section>

        <section className="card" style={{ marginBottom: 14 }}>
          <h2 style={{ fontSize: "1.05rem", marginTop: 0 }}>入れる物</h2>
          <table className="ab-setup-table">
            <thead>
              <tr>
                <th>物</th>
                <th>要る人</th>
                <th>用途</th>
              </tr>
            </thead>
            <tbody>
              {info.install.map((r) => (
                <tr key={r.name}>
                  <td>
                    <strong>{r.name}</strong>
                  </td>
                  <td>{r.need}</td>
                  <td className="meta">{r.why}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className="card" style={{ marginBottom: 14 }}>
          <h2 style={{ fontSize: "1.05rem", marginTop: 0 }}>profile.yaml の書き方</h2>
          <p>
            見本 <code>config/profile.example.yaml</code> を <code>config/profile.yaml</code> に写し、自分の値に変えます。
            秘密の値（パスワード・鍵・トークン）は書かず、鍵は <strong>env の名前</strong> だけ（値は .env か 1Password）。
            プロンプトの <code>{"{{chat.channels.report}}"}</code> のような所に差し込まれます。配布用のプロンプトは変数のまま残ります。
          </p>
          <p>
            <CopyButton text={info.profile_example} label="見本をコピー" />
          </p>
          <details>
            <summary>見本の中身</summary>
            <pre>{info.profile_example}</pre>
          </details>
        </section>

        <section className="card" style={{ marginBottom: 14 }}>
          <h2 style={{ fontSize: "1.05rem", marginTop: 0 }}>導入の聞き取りプロンプト（5ステップ）</h2>
          {info.hearing_prompt ? (
            <>
              <p className="meta">B-1〜B-5 を1つずつ貼ります。質問は1回3つまで、最後に【設定】を1つの枠で出します。</p>
              <p>
                <CopyButton text={info.hearing_prompt} label="全文をコピー" />
              </p>
              <details>
                <summary>全文を見る</summary>
                <pre>{info.hearing_prompt}</pre>
              </details>
            </>
          ) : (
            <p className="meta">聞き取りプロンプトの写しがありません（社員ビルダー/導入の聞き取りプロンプト.md）。</p>
          )}
          <p className="meta">{info.source_note}</p>
        </section>
      </div>
      </div>
    </Shell>
  );
}

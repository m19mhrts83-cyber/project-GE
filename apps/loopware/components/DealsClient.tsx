"use client";

import { useEffect, useState } from "react";
import { logged } from "@/lib/logPulse";
import { ACT_LABEL, availableActs, type DealAct, type DealCard, type RequestKind, type RequestView } from "@/lib/dealsCore";

/**
 * 物件（/deals・アイテム307）。物件ごとに「問い合わせメールを書く」「詳しい調査に回す」「見送る」。
 * 押したら判断ログに1行・依頼を1行（見送りは物件を見送りに）。送信はしない。
 */

const ACT_CLASS: Record<DealAct, string> = { inquiry_draft: "d-take", deep_research: "d-take primary", pass: "d-skip" };
/** ボタンの字（スマホで1行に収まる短さ）。正式名は ACT_LABEL */
const BTN: Record<DealAct, string> = { inquiry_draft: "問合せ下書き", deep_research: "調査に回す", pass: "見送る" };
const BTN_AGAIN: Record<RequestKind, string> = { inquiry_draft: "書き直す", deep_research: "調べ直す" };
const KIND_NAME: Record<RequestKind, string> = { inquiry_draft: "下書き", deep_research: "調査" };
const VERDICT: Record<string, string> = { go_view: "内見に行く価値あり", pass: "見送り寄り", unsure: "決めきれない" };

function uid(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  }
}

function man(n: number | null): string {
  return n === null ? "—" : `${Math.round(n).toLocaleString()}万`;
}

function dayLabel(iso: string | null): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "";
  return new Date(t).toLocaleDateString("ja-JP", { month: "numeric", day: "numeric", timeZone: "Asia/Tokyo" });
}

function str(v: unknown): string {
  return v === null || v === undefined ? "" : String(v);
}

function list(v: unknown): string[] {
  return Array.isArray(v) ? v.map((x) => (typeof x === "string" ? x : str((x as { title?: string; url?: string })?.title || (x as { url?: string })?.url))).filter(Boolean) : [];
}

function ResultBlock({ r }: { r: RequestView }) {
  if (r.status === "failed" || r.status === "cancelled") {
    return r.error ? <p className="meta" style={{ margin: 0, color: "var(--alert)" }}>{r.error}</p> : null;
  }
  if (r.status !== "done" || !r.result) return null;
  const res = r.result;
  if (r.kind === "inquiry_draft") {
    return (
      <details>
        <summary className="meta">下書きを見る（まだ送っていません）</summary>
        {str(res.to) ? <p className="meta" style={{ margin: "6px 0 0" }}>宛先: {str(res.to)}</p> : null}
        {str(res.subject) ? <p style={{ margin: "6px 0 0", fontWeight: 700 }}>{str(res.subject)}</p> : null}
        <pre style={{ whiteSpace: "pre-wrap", margin: "6px 0 0", fontFamily: "inherit" }}>{str(res.body)}</pre>
        <p className="meta" style={{ margin: "6px 0 0" }}>送るのは今までどおり（114 の問合せYes／KURASHIFT の送信）。</p>
      </details>
    );
  }
  const points = list(res.points);
  const sources = list(res.sources);
  return (
    <div style={{ display: "grid", gap: 4 }}>
      {str(res.verdict) ? <p style={{ margin: 0, fontWeight: 700 }}>見立て: {VERDICT[str(res.verdict)] || str(res.verdict)}</p> : null}
      {str(res.summary) ? <p className="meta" style={{ margin: 0 }}>{str(res.summary)}</p> : null}
      {points.length ? (
        <ul className="meta" style={{ margin: 0, paddingLeft: 18 }}>
          {points.slice(0, 8).map((p, i) => <li key={i}>{p}</li>)}
        </ul>
      ) : null}
      {sources.length ? <p className="meta" style={{ margin: 0 }}>調べた所: {sources.slice(0, 5).join("／")}</p> : null}
    </div>
  );
}

export default function DealsClient() {
  const [cards, setCards] = useState<DealCard[] | null>(null);
  const [shownAt] = useState(() => new Date().toISOString());
  const [ready, setReady] = useState(true);
  const [days, setDays] = useState(14);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [errs, setErrs] = useState<Record<string, string>>({});

  async function load() {
    try {
      const r = await fetch("/api/deals", { cache: "no-store" });
      const j = await r.json();
      if (!j.ok) throw new Error(j.error || "読めませんでした");
      setCards(j.cards || []);
      setReady(j.requestsReady !== false);
      if (j.recentDays) setDays(j.recentDays);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
      setCards([]);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function act(c: DealCard, a: DealAct) {
    setBusy((b) => ({ ...b, [c.id]: true }));
    setErrs((x) => ({ ...x, [c.id]: "" }));
    setNotes((x) => ({ ...x, [c.id]: "" }));
    try {
      const r = await fetch("/api/deals/act", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ dealId: c.id, act: a, idemKey: `lw-deal-${uid()}`, shownAt }),
      });
      const j = await r.json();
      if (!j.ok) throw new Error(j.error || `失敗（${r.status}）`);
      // 保存（判断ログ）と依頼（キュー）を分けて見せる
      const parts: string[] = [j.decision?.persisted ? "判断ログに記録" : `判断ログは未保存（${j.decision?.reason || "?"}）`];
      if (a === "pass") parts.push("見送りにしました");
      else if (j.queued?.ok) parts.push(j.queued.duplicate ? "依頼は前から入っています" : "依頼を積みました");
      else parts.push(`依頼は積めませんでした（${j.queued?.reason || "?"}）`);
      setNotes((x) => ({ ...x, [c.id]: parts.join("・") }));
      logged({ beads: [a === "pass" ? "ng" : "take"], label: ACT_LABEL[a] });
      // 画面の状態は読み直して確かめる（押した結果を推測で塗らない）
      await load();
    } catch (e) {
      setErrs((x) => ({ ...x, [c.id]: `記録できませんでした: ${e instanceof Error ? e.message : String(e)}` }));
    } finally {
      setBusy((b) => ({ ...b, [c.id]: false }));
    }
  }

  const open = cards ? cards.filter((c) => !c.passed && !Object.keys(c.requests).length).length : null;

  return (
    <div className="desk">
      <header>
        <div className="eyebrow acc">物件</div>
        <strong className="desk-count">
          <b>{open ?? "…"}</b> 件 未判断
        </strong>
      </header>
      <p className="meta">直近{days}日の新着（114 の一次判定で残った物）です。問い合わせは下書きまで。送るのは今までどおりの了承の流れです。</p>
      {!ready ? <p className="meta" style={{ color: "var(--alert)" }}>依頼の置き場（loopware_deal_requests）がまだ作られていません。判断ログだけ残ります。</p> : null}
      {msg ? <p className="meta" style={{ color: "var(--alert)" }}>{msg}</p> : null}
      {cards && !cards.length ? (
        <div className="glass desk-empty">
          <p className="desk-empty-title">判断待ちの物件はありません</p>
        </div>
      ) : null}
      {(cards || []).map((c) => {
        const acts = availableActs(c);
        const reqs = Object.values(c.requests).filter(Boolean) as RequestView[];
        return (
          <article key={c.id} className="glass left-card" style={c.passed ? { opacity: 0.75 } : undefined}>
            <div className="desk-meta">
              <span>{c.area || "所在地 —"}</span>
              <span className="mono">{dayLabel(c.seenAt)}</span>
              {c.score !== null ? <span className="pill">点 {c.score}</span> : null}
              {c.passed ? <span className="pill">見送り</span> : null}
            </div>
            <div className="left-subject">{c.url ? <a href={c.url} target="_blank" rel="noreferrer">{c.title}</a> : c.title}</div>
            <p className="meta" style={{ margin: 0 }}>
              {man(c.priceMan)}
              {c.yieldPct !== null ? `／利回り ${c.yieldPct}%` : ""}
              {c.inquiry !== "none" ? `／問合せ: ${c.inquiry}` : ""}
            </p>
            {reqs.length ? (
              <div className="desk-meta">
                {reqs.map((r) => (
                  <span key={r.kind} className={r.tone === "fail" ? "pill hes" : "pill"}>
                    {KIND_NAME[r.kind]}: {r.label}
                    {r.by === "bot" ? "（ボット）" : ""}
                  </span>
                ))}
              </div>
            ) : null}
            {reqs.map((r) => <ResultBlock key={`r-${r.kind}`} r={r} />)}
            {acts.length ? (
              <div className="btn-row deal-acts">
                {acts.map((a) => (
                  <button key={a} className={ACT_CLASS[a]} title={ACT_LABEL[a]} aria-label={ACT_LABEL[a]} disabled={!!busy[c.id]} onClick={() => void act(c, a)}>
                    {a !== "pass" && c.requests[a]?.status === "done" ? BTN_AGAIN[a] : BTN[a]}
                  </button>
                ))}
              </div>
            ) : null}
            {notes[c.id] ? <p className="meta" style={{ margin: 0 }}>{notes[c.id]}</p> : null}
            {errs[c.id] ? <p className="meta" style={{ margin: 0, color: "var(--alert)" }}>{errs[c.id]}</p> : null}
          </article>
        );
      })}
    </div>
  );
}

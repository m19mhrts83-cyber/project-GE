"use client";
import { useState } from "react";
import { APPROACH_LABEL, sortLenders, timeline, type Lender, type LoanInfo, type LenderIntel } from "@/lib/lenderTimeline";
import { LOAN_CHANNELS, LOAN_STATUSES, type LoanConsult } from "@/lib/reLoanConsults";
const REGION_LABEL: Record<string, string> = { tokai: "東海", aichi: "愛知", gifu: "岐阜", mie: "三重", shizuoka: "静岡", sendai: "仙台", miyagi: "宮城", yamagata: "山形", gunma: "群馬", kinki: "近畿", national: "全国系" };
type Packet = { consults: LoanConsult[] | null; loans: LoanInfo[] | null; intel: LenderIntel[] | null; more: boolean; consultError: string | null; loanError: string | null; intelError: string | null };
function LenderDetail({ lender }: { lender: Lender }) {
  const [data, setData] = useState<Packet | null>(null);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  async function load(next = 0) {
    setBusy(true); setError("");
    try {
      const r = await fetch(`/api/re/lenders/${encodeURIComponent(lender.id)}?offset=${next}`, { cache: "no-store" });
      if (!r.ok) throw new Error("記録を取得できません。再読込してください。");
      const p: Packet = await r.json();
      setData(old => next && old ? { ...p, consults: [...(old.consults || []), ...(p.consults || [])], loans: [...(old.loans || []), ...(p.loans || [])], intel: [...(old.intel || []), ...(p.intel || [])] } : p);
      setOffset(next);
    } catch (e) { setError(e instanceof Error ? e.message : "取得に失敗しました"); }
    finally { setBusy(false); }
  }
  async function save(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); const form = e.currentTarget;
    const body = Object.fromEntries(new FormData(form));
    setBusy(true); setError(""); setSaved(false);
    try {
      const r = await fetch(`/api/re/lenders/${encodeURIComponent(lender.id)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) { const p = await r.json(); throw new Error(p.error || "保存できませんでした"); }
      form.reset(); setSaved(true); await load();
    } catch (e) { setError(e instanceof Error ? e.message : "保存に失敗しました"); }
    finally { setBusy(false); }
  }
  const events = timeline(data?.consults || [], data?.loans || [], data?.intel || []);
  return <details className="card lender-row" onToggle={e => { if (e.currentTarget.open && !data && !busy) void load(); }}>
    <summary style={{ cursor: "pointer", minHeight: 44, padding: "6px 0" }}>
      <strong>{lender.display_name || lender.name}</strong>
      <span style={{ display: "block", paddingLeft: 18, marginTop: 6 }}>{APPROACH_LABEL[lender.approach] || "未確認"}{lender.case_report ? " · 融資事例あり" : ""}</span>
      {!!lender.region_tags?.length && <small style={{ display: "block", paddingLeft: 18 }}>{lender.region_tags.map(t => REGION_LABEL[t] || t).join(" · ")}</small>}
    </summary>
    {lender.matsuno_notes && <p style={{ whiteSpace: "pre-wrap" }}>{lender.matsuno_notes}</p>}
    {lender.store_page_label && <p className="muted">店舗情報: {lender.store_page_label}</p>}
    <h3>アプローチ結果と融資情報</h3>
    <p className="muted">読み込んだ記録を新しい順に表示。融資情報の日付は月までです。表記が一致しない情報は含みません。</p>
    {busy && <p role="status">読み込み・保存中…</p>}
    {error && <p role="alert">{error}</p>}
    {data?.consultError && <p role="alert">{data.consultError}</p>}
    {data?.loanError && <p role="alert">{data.loanError}</p>}
    {data?.intelError && <p role="alert">{data.intelError}</p>}
    <button type="button" className="btn" disabled={busy} onClick={() => void load()}>再読込</button>
    {data && !events.length && !data.consultError && !data.loanError && !data.intelError && <p>記録はまだありません。</p>}
    <ol style={{ listStyle: "none", padding: 0 }}>{events.map(event => <li key={event.key} style={{ borderLeft: "3px solid var(--border, #ddd)", padding: "0 0 18px 12px", marginTop: 16 }}>
      <small>{event.date || "日付未確認"}</small><br /><strong>{event.label}</strong>
      <p style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{event.body || "内容未記入"}</p>
    </li>)}</ol>
    {data?.more && <button className="btn" disabled={busy || !!data.consultError || !!data.loanError || !!data.intelError} onClick={() => void load(offset + 100)}>さらに読み込む</button>}
    <details style={{ marginTop: 16 }}>
      <summary style={{ minHeight: 44, cursor: "pointer" }}>アプローチ結果を記録する</summary>
      <form onSubmit={save} style={{ display: "grid", gap: 12 }}>
        <label>打診日（必須）<input name="consulted_on" type="date" required /></label>
        <label>支店<input name="lender_branch" maxLength={200} /></label>
        <label>担当者・紹介者<input name="via_person" maxLength={200} /></label>
        <label>方法<select name="channel"><option value="">未確認</option>{LOAN_CHANNELS.map(c => <option key={c}>{c}</option>)}</select></label>
        <label>打診した内容<textarea name="ask_notes" rows={3} maxLength={5000} /></label>
        <label>回答日<input name="response_on" type="date" /></label>
        <label>結果<select name="status">{LOAN_STATUSES.map(s => <option key={s}>{s}</option>)}</select></label>
        <label>相手に言われたこと<textarea name="reason" rows={3} maxLength={5000} /></label>
        <label>次の一手<input name="next_action" maxLength={1000} /></label>
        <button className="btn" disabled={busy}>記録を保存</button>
        {saved && <p role="status">保存しました。</p>}
      </form>
    </details>
  </details>;
}
export default function LenderDirectory({ lenders }: { lenders: Lender[] }) {
  const [query, setQuery] = useState(""); const [onlyYes, setOnlyYes] = useState(false);
  const rows = sortLenders(lenders).filter(l => (!onlyYes || l.approach === "yes") && `${l.name} ${l.display_name || ""}`.normalize("NFKC").toLowerCase().includes(query.normalize("NFKC").toLowerCase()));
  return <div>
    <p>登録 <strong>{lenders.length}</strong> 行 · ○ <strong>{lenders.filter(l => l.approach === "yes").length}</strong> 行</p>
    <label>金融機関を探す<input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="金融機関名" /></label>
    <label style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 44 }}><input style={{ width: "auto" }} type="checkbox" checked={onlyYes} onChange={e => setOnlyYes(e.target.checked)} />○ だけ表示</label>
    {!rows.length && <p>{lenders.length ? "条件に合う金融機関はありません。" : "一覧がまだ登録されていません。"}</p>}
    <div style={{ display: "grid", gap: 12 }}>{rows.map(l => <LenderDetail key={l.id} lender={l} />)}</div>
    <style>{`.lender-row{min-width:0;overflow-wrap:anywhere}.lender-row input,.lender-row textarea,.lender-row select{display:block;box-sizing:border-box;width:100%;max-width:100%;font:inherit;min-height:44px}.lender-row label{display:block}`}</style>
  </div>;
}

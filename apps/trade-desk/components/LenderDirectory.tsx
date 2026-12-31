"use client";
import { jsonResponse } from "@/lib/lenderResponse";
import { useState } from "react";
import { APPROACH_LABEL, sortLenders, sourceGroups, relationshipLabel, RELATIONSHIP_DEFINITION, type Lender, type LoanInfo, type LenderIntel } from "@/lib/lenderTimeline";
import { LOAN_CHANNELS, LOAN_PURPOSES, LOAN_STATUSES, type LoanConsult } from "@/lib/reLoanConsults";
const REGION_LABEL: Record<string, string> = { tokai: "東海", aichi: "愛知", gifu: "岐阜", mie: "三重", shizuoka: "静岡", sendai: "仙台", miyagi: "宮城", yamagata: "山形", gunma: "群馬", kinki: "近畿", national: "全国系" };
type Packet = { consults: LoanConsult[] | null; loans: LoanInfo[] | null; intel: LenderIntel[] | null; more: boolean; consultError: string | null; loanError: string | null; intelError: string | null };
function LenderDetail({ lender, onRelationshipChange }: { lender: Lender; onRelationshipChange: (status: Lender["relationship_status"]) => void }) {
  const [relationship, setRelationship] = useState(lender.relationship_status || "");
  const [relationshipSaved, setRelationshipSaved] = useState(false);
  async function saveRelationship(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); setBusy(true); setError(""); setRelationshipSaved(false);
    try {
      const r = await fetch(`/api/re/lenders/${encodeURIComponent(lender.id)}/relationship`, {method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({relationship_status:relationship || null})});
      const p = await jsonResponse(r);
      onRelationshipChange(p.relationship_status);
      setRelationshipSaved(true);
    } catch(e) {setError(e instanceof Error ? e.message : "取引状態を保存できませんでした");}
    finally {setBusy(false);}
  }
  const [data, setData] = useState<Packet | null>(null);
  const [editing, setEditing] = useState<LoanConsult | null>(null);
  const [pages, setPages] = useState<Record<string, number>>({consults: 0, loans: 0, intel: 0});
  const [more, setMore] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  async function load(append = false) {
    setBusy(true); setError("");
    const streams = ["consults", "loans", "intel"] as const;
    const errorKeys = {consults:"consultError",loans:"loanError",intel:"intelError"} as const;
    await Promise.all(streams.map(async kind => {
      if (append && (!more[kind] || data?.[errorKeys[kind]])) return;
      const next = append ? (pages[kind] || 0) + 100 : 0;
      try {
        const r = await fetch(`/api/re/lenders/${encodeURIComponent(lender.id)}?offset=${next}&kind=${kind}`, {cache:"no-store"});
        const p: Packet = await jsonResponse(r);
        setData(old => ({...(old || {consults:[],loans:[],intel:[],more:false,consultError:null,loanError:null,intelError:null}),
          [kind]: append ? Array.from(new Map([...(old?.[kind] || []), ...(p[kind] || [])].map(row => ["loan_item_id" in row ? row.loan_item_id : row.id, row])).values()) : p[kind], [errorKeys[kind]]:p[errorKeys[kind]]}));
        setMore(old => ({...old,[kind]:p.more}));
        if (!p[errorKeys[kind]]) setPages(old => ({...old,[kind]:next}));
      } catch(e) { setError(e instanceof Error ? e.message : "取得できませんでした"); }
    }));
    setBusy(false);
  }
  async function save(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); const form = e.currentTarget;
    const body = {...Object.fromEntries(new FormData(form)), ...(editing ? {consult_id:editing.id} : {})};
    setBusy(true); setError(""); setSaved(false);
    try {
      const r = await fetch(`/api/re/lenders/${encodeURIComponent(lender.id)}`, { method: editing ? "PATCH" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await jsonResponse(r);
      form.reset(); setEditing(null); setSaved(true); await load();
    } catch (e) { setError(e instanceof Error ? e.message : "保存に失敗しました"); }
    finally { setBusy(false); }
  }
  const groups = sourceGroups(data?.consults || [], data?.loans || [], data?.intel || []);
  return <details className="card lender-row" data-approach={lender.approach} onToggle={e => { if (e.currentTarget.open && !data && !busy) void load(); }}>
    <summary style={{ cursor: "pointer", minHeight: 44, padding: "6px 0" }}>
      <strong>{lender.display_name || lender.name}</strong>
      <span className={`relationship ${lender.relationship_status === "active" ? "is-active" : ""}`}>{relationshipLabel(lender.relationship_status)}</span>
      <small className="source-help" style={{display:"block",marginLeft:18}}>{RELATIONSHIP_DEFINITION}</small>
      <span style={{ display: "block", paddingLeft: 18, marginTop: 6 }}><span className="approach-badge">{APPROACH_LABEL[lender.approach] || "未確認"}</span>{lender.case_report ? " · 融資事例あり" : ""}</span>
      {!!lender.region_tags?.length && <small style={{ display: "block", paddingLeft: 18 }}>{lender.region_tags.map(t => REGION_LABEL[t] || t).join(" · ")}</small>}
    </summary>
    <p className="source-help">{RELATIONSHIP_DEFINITION}</p>
    <form onSubmit={saveRelationship} style={{display:"flex",flexWrap:"wrap",gap:8,alignItems:"end",marginTop:12}}>
      <label style={{flex:"1 1 160px"}}>取引状態<select value={relationship} onChange={e=>{setRelationship(e.target.value);setRelationshipSaved(false);}} disabled={busy}>
        <option value="">未確認</option><option value="active">取引中</option><option value="ended">取引終了</option>
      </select></label>
      <button className="btn" disabled={busy}>取引状態を保存</button>
      {relationshipSaved && <span role="status">取引状態を保存しました。</span>}
    </form>
    {lender.store_page_label && <p className="muted">店舗情報: {lender.store_page_label}</p>}
    <p className="muted">出どころごとに、新しい順で表示します。○は候補の印で、取引中とは別です。</p>
    {busy && <p role="status">読み込み・保存中…</p>}
    {error && <p role="alert">{error}</p>}
    {data?.consultError && <p role="alert">{data.consultError}</p>}
    {data?.loanError && <p role="alert">{data.loanError}</p>}
    {data?.intelError && <p role="alert">{data.intelError}</p>}
    <button type="button" className="btn" disabled={busy} onClick={() => void load()}>再読込</button>
    {groups.map(group => <section key={group.id} className={`lender-source source-${group.id}`} aria-label={group.title}>
      <h2>{group.title}</h2><p className="source-help">{group.description}</p>
      {group.id === "personal" && lender.matsuno_notes && <div className="owner-note"><strong>自分のメモ</strong><p>{lender.matsuno_notes}</p></div>}
      <ol>{group.events.map(event => <li key={event.key}>
        <small>{event.date || "日付未確認"}</small><br/><strong>{event.label}</strong><p>{event.body || "内容未記入"}</p>
      </li>)}</ol>
      {data && !busy && !group.events.length && !(group.id === "personal" && lender.matsuno_notes) && !(group.id === "personal" ? data.consultError || data.intelError : group.id === "community" ? data.loanError || data.intelError : data.intelError) && <p className="source-help">{group.id === "personal" ? "自分の記録はまだありません。" : group.id === "community" ? "一致する融資情報はまだありません。表記が異なる情報は含みません。" : "参考資料はまだありません。"}</p>}
      {group.id === "community" && <p className="source-help">融資情報の日付は月まで。未確認の事例はラベルを付けています。</p>}
    </section>)}
    {Object.entries(more).some(([k,v]) => v && !data?.[{consults:"consultError",loans:"loanError",intel:"intelError"}[k] as "consultError"]) && <button className="btn" disabled={busy} onClick={() => void load(true)}>さらに読み込む</button>}
    {(data?.consults || []).filter(c => !c.deal_id && !c.loan_id).map(c => <button className="btn" key={c.id} disabled={busy} onClick={() => {setEditing(c);setSaved(false);}}>打診を編集: {c.consulted_on || "日付未確認"} · {c.status}</button>)}
    <details open={editing ? true : undefined} style={{ marginTop: 16 }}>
      <summary style={{ minHeight: 44, cursor: "pointer" }}>自分の打診を記録する</summary>
      <form key={editing?.id || "new"} onSubmit={save} style={{ display: "grid", gap: 12 }}>
        <label>用途<select name="purpose" defaultValue={editing?.purpose || "購入"}>{LOAN_PURPOSES.map(p => <option key={p}>{p}</option>)}</select></label>
        <label>打診日（必須）<input name="consulted_on" defaultValue={editing?.consulted_on || ""} type="date" required /></label>
        <label>支店<input name="lender_branch" defaultValue={editing?.lender_branch || ""} maxLength={200} /></label>
        <label>担当者・紹介者<input name="via_person" defaultValue={editing?.via_person || ""} maxLength={200} /></label>
        <label>方法<select name="channel" defaultValue={editing?.channel || ""}><option value="">未確認</option>{LOAN_CHANNELS.map(c => <option key={c}>{c}</option>)}</select></label>
        <label>打診した内容<textarea name="ask_notes" defaultValue={editing?.ask_notes || ""} rows={3} maxLength={5000} /></label>
        <label>回答日<input name="response_on" defaultValue={editing?.response_on || ""} type="date" /></label>
        <label>結果<select name="status" defaultValue={editing?.status || ""}>{LOAN_STATUSES.map(s => <option key={s}>{s}</option>)}</select></label>
        <label>相手に言われたこと<textarea name="reason" defaultValue={editing?.reason || ""} rows={3} maxLength={5000} /></label>
        <label>次の一手<input name="next_action" defaultValue={editing?.next_action || ""} maxLength={1000} /></label>
        <button className="btn" disabled={busy}>{editing ? "変更を保存" : "記録を保存"}</button>
        {editing && <button type="button" onClick={() => setEditing(null)}>編集をやめる</button>}
        {saved && <p role="status">保存しました。</p>}
      </form>
    </details>
  </details>;
}
export default function LenderDirectory({ lenders }: { lenders: Lender[] }) {
  const [onlyTrading, setOnlyTrading] = useState(false);
  const [relationships, setRelationships] = useState<Record<string, Lender["relationship_status"]>>({});
  const current = lenders.map(l => Object.hasOwn(relationships, l.id) ? {...l, relationship_status:relationships[l.id]} : l);
  const [query, setQuery] = useState(""); const [onlyYes, setOnlyYes] = useState(false);
  const rows = sortLenders(current).filter(l => (!onlyTrading || l.relationship_status === "active") && (!onlyYes || l.approach === "yes") && `${l.name} ${l.display_name || ""}`.normalize("NFKC").toLowerCase().includes(query.normalize("NFKC").toLowerCase()));
  return <div className="lender-directory">
    <p>登録 <strong>{lenders.length}</strong> 行 · ○ <strong>{lenders.filter(l => l.approach === "yes").length}</strong> 行</p>
    <label>金融機関を探す<input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="金融機関名" /></label>
    <label style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 44 }}><input style={{ width: "auto" }} type="checkbox" checked={onlyYes} onChange={e => setOnlyYes(e.target.checked)} />○ だけ表示</label>
    <label style={{display:"flex",alignItems:"center",gap:8,minHeight:44}}><input type="checkbox" style={{width:"auto"}} checked={onlyTrading} onChange={e=>setOnlyTrading(e.target.checked)}/>取引中だけ表示</label>
    <p className="source-help">{RELATIONSHIP_DEFINITION}</p>
    {!rows.length && <p>{lenders.length ? "条件に合う金融機関はありません。" : "一覧がまだ登録されていません。"}</p>}
    <div style={{ display: "grid", gap: 12 }}>{rows.map(l => <LenderDetail key={l.id} lender={l} onRelationshipChange={status=>setRelationships(old=>({...old,[l.id]:status}))} />)}</div>
    <style>{`.lender-directory>label>input[type=search]{display:block;width:100%;box-sizing:border-box;min-height:44px;font:inherit;margin:8px 0}.relationship{display:inline-block;margin:8px 0 0 18px;padding:3px 8px;border:1px solid var(--line-strong);border-radius:99px;font-size:12px}.relationship.is-active{background:var(--accent);color:white;border-color:var(--accent);font-weight:700}.approach-badge{display:inline-block;padding:2px 11px;border-radius:99px;font-size:13px;font-weight:700;color:var(--muted);background:var(--surface-2)}.lender-source{padding:16px;margin-top:18px;border-radius:12px;border:1px solid var(--line);border-left:4px solid var(--muted)}.source-personal{background:color-mix(in srgb,var(--warn-soft) 45%,var(--card));border-left-color:var(--med)}.source-community{background:color-mix(in srgb,var(--ok-soft) 50%,var(--card));border-left-color:var(--ok)}.source-reference{background:var(--card-soft);border-left-color:var(--muted)}.lender-row[data-approach=yes] .approach-badge{color:var(--ok);background:var(--ok-soft)}.lender-row[data-approach=maybe] .approach-badge{color:var(--med);background:var(--warn-soft)}.lender-row[data-approach=no] .approach-badge{color:var(--high);background:var(--bad-soft)}.lender-source h2{font-size:17px;margin:0 0 8px}.source-help{font-size:13px;color:var(--muted);line-height:1.6;margin:8px 0}.lender-source ol{list-style:none;padding:0;margin:0}.lender-source li{border-top:1px solid var(--line);padding-top:12px;margin-top:14px}.lender-source li p,.owner-note p{white-space:pre-wrap;line-height:1.7;margin:8px 0}.lender-row{min-width:0;overflow-wrap:anywhere}.lender-row input,.lender-row textarea,.lender-row select{display:block;box-sizing:border-box;width:100%;max-width:100%;font:inherit;min-height:44px}.lender-row label{display:block}`}</style>
  </div>;
}

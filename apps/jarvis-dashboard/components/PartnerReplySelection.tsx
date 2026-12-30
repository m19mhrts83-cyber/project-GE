"use client";
import { useState } from "react";
import DraftWorkbench from "./DraftWorkbench";
import type { PendingReply } from "@/lib/commHistoryServer";
export default function PartnerReplySelection({ items }: { items: PendingReply[] }) {
  const [selected, setSelected] = useState(items.length === 1 ? items[0].id : "");
  const row = items.find(r => r.id === selected);
  return <section className="card"><h2>返すメールを選ぶ</h2><select aria-label="返すメール" value={selected} onChange={e => setSelected(e.target.value)}><option value="">選んでください</option>{items.map(r => <option key={r.id} value={r.id}>{r.subject || "件名なし"}</option>)}</select>
    {row && <><h3>元メール全文</h3><pre className="orig-body">{row.original_body || "本文を確認できません"}</pre><DraftWorkbench key={row.id} id={row.id} path={"/partners"} subject={row.subject} toEmail={row.from_email} partner={row.partner} folder={row.folder} lane="partner" originalBody={row.original_body} draftText={row.draft_text} payload={row.payload} status="pending" gmailReady={true} /></>}
  </section>;
}

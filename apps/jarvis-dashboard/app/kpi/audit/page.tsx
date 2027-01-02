import { notFound } from "next/navigation";
import Shell from "@/components/Shell";
import { AuditView } from "@/components/kpi/AuditParts";
import { auditQuery, loadAuditForViewer } from "@/lib/kpiAudit";
import { loadAudit } from "@/lib/kpiReportLoad";
import { createClient } from "@/lib/supabase/server";

export const dynamic = "force-dynamic";

/** 監査の画面（アイテム855）。松野さん本人の役だけ。ボットの役・役が確かめられない時は「ページが無い」にする */
export default async function KpiAuditPage({ searchParams }: { searchParams: Promise<{ audit?: string }> }) {
  const { audit: variant } = await searchParams;
  const { data: viewer, error } = await (await createClient()).rpc("send_approval_viewer");
  const audit = await loadAuditForViewer(error ? null : viewer, () => loadAudit(variant));
  if (!audit.allowed) notFound();
  return (
    <Shell active="/kpi">
      <div className="kpi-page kb">
        <header className="kb-head">
          <h1>監査</h1>
          <a href={`/kpi${auditQuery(variant)}`}>KPI に戻る</a>
        </header>
        <AuditView data={audit.data} />
      </div>
    </Shell>
  );
}

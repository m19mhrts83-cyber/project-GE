import Shell from "@/components/Shell";
import RealEstateLaneNav from "@/components/RealEstateLaneNav";
import LenderDirectory from "@/components/LenderDirectory";
import { createClient } from "@/lib/supabase/server";
import type { Lender } from "@/lib/lenderTimeline";
import { redirect } from "next/navigation";

export const dynamic = "force-dynamic";
export default async function LendersPage() {
  const db = await createClient();
  const { data: { user } } = await db.auth.getUser();
  if (!user) redirect("/login?next=/realestate/lenders");
  const rows: Lender[] = [];
  let failed = false;
  for (let offset = 0; ; offset += 500) {
    const { data, error } = await db.from("kurashift_lenders")
      .select("*")
      .eq("active", true).order("id").range(offset, offset + 499);
    if (error) { failed = true; break; }
    rows.push(...(data || []).map(r => ({id:r.id,name:r.name,display_name:r.display_name,category:r.category,approach:r.approach,case_report:r.case_report,matsuno_notes:r.matsuno_notes,store_page_label:r.store_page_label,region_tags:r.region_tags,relationship_status:r.relationship_status})));
    if ((data?.length || 0) < 500) break;
  }
  return <Shell active="/realestate" email={user.email || null}>
    <RealEstateLaneNav active="d-lenders" />
    <p className="page-kicker">③-D · 融資</p><h1>金融機関アプローチ先</h1>
    <p className="sub">○ の候補を先頭に表示。金融機関を開くと、打診・回答と融資情報をまとめて確認できます。</p>
    {failed ? <p role="alert">一覧を取得できませんでした。時間を置いて再読込してください。</p> : <LenderDirectory lenders={rows} />}
  </Shell>;
}

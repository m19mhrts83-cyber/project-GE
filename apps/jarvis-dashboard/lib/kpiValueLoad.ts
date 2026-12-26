/** Server-only, service role + earnings profile. No fallback to public/anon. */
import type { SupabaseClient } from '@supabase/supabase-js';
import { VALUE_STAGES, type ValueRow } from './kpiValue';
export async function loadValue(sb: SupabaseClient | null): Promise<ValueRow[] | null> {
  if (!sb) return null;
  try {
    const res=await sb.schema('earnings').from('kpi_value_pipeline').select('*').limit(100);
    if(res.error||!res.data?.length||res.data.length>=100)return null;
    const rows=res.data as ValueRow[];
    if(rows.some(r=>!VALUE_STAGES.includes(r.stage)||!VALUE_STAGES.includes(r.current_stage)||!['red','yellow','green','none'].includes(r.signal)||typeof r.is_gate!=='boolean'||(r.value!=null&&!Number.isFinite(r.value))))return null;
    return rows;
  }catch{return null;}
}

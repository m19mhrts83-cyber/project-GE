import { NextResponse, type NextRequest } from "next/server";
import { getAgentFlow } from "@/lib/agentFlowData";
import { assembleIketomoPrompt, parseIketomoTemplate, type IketomoTemplate } from "@/lib/iketomoPrompt";
import { createServiceClient } from "@/lib/supabase/admin";
import { createClient } from "@/lib/supabase/server";

/**
 * 社員ページ「この社員を作る」のプロンプトを、いけともさんの原文の型で組み立てる（2026-12-06）。
 * 型は Supabase agent_prompt_templates（service_role だけが読める）。ログインした人にだけ返す。
 * 読めない・型が崩れている時は { ok:false } を返し、画面は公開の自作の文のまま（落ちない）。
 * 配布用（share）はここを通さない（原文を配らない）。
 */
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 10;

const TEMPLATE_KEY = "flowforge_companion";
const CACHE_MS = 5 * 60 * 1000;
let cache: { at: number; tpl: IketomoTemplate | null; version: string } | null = null;

async function loadTemplate(): Promise<{ tpl: IketomoTemplate | null; version: string; reason?: string }> {
  if (cache && Date.now() - cache.at < CACHE_MS) return cache;
  const sb = createServiceClient();
  if (!sb) return { tpl: null, version: "", reason: "storage_not_configured" };
  const { data, error } = await sb
    .from("agent_prompt_templates")
    .select("version, body")
    .eq("key", TEMPLATE_KEY)
    .eq("active", true)
    .maybeSingle();
  if (error) return { tpl: null, version: "", reason: "template_read_failed" };
  const tpl = parseIketomoTemplate(data?.body);
  if (!tpl) return { tpl: null, version: "", reason: data ? "template_invalid" : "template_missing" };
  cache = { at: Date.now(), tpl, version: String(data?.version || "") };
  return cache;
}

const noStore = { headers: { "Cache-Control": "private, no-store" } };

export async function GET(request: NextRequest) {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) return NextResponse.json({ ok: false, reason: "login_required" }, { status: 401, ...noStore });

  const id = (request.nextUrl.searchParams.get("id") || "").trim();
  const parts = /^[0-9A-Za-z_-]{1,20}$/.test(id) ? getAgentFlow(id)?.prompts?.iketomo : undefined;
  if (!parts) return NextResponse.json({ ok: false, reason: "no_parts" }, noStore);
  try {
    const { tpl, version, reason } = await loadTemplate();
    if (!tpl) return NextResponse.json({ ok: false, reason }, noStore);
    return NextResponse.json(
      { ok: true, text: assembleIketomoPrompt(tpl, parts), version, source_line: parts.source_line },
      noStore,
    );
  } catch {
    return NextResponse.json({ ok: false, reason: "assemble_failed" }, noStore);
  }
}

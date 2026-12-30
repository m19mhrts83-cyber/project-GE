import type { SupabaseClient } from "@supabase/supabase-js";
import type { SeedTopic } from "@/lib/seed312";
import { readAllPages } from "@/lib/pages";

/**
 * 312 collect（scripts/jarvis_todoist_312_collect.py）が入れた本物のお題。
 * まだ決めていないもの（status=open）を新しい順に全部返す。見本（seed）は含めない。
 * 件数の上限は付けない（札と一覧が違う上限で数えてずれたため）。
 */
export async function loadOpenTopics312(sb: SupabaseClient): Promise<SeedTopic[]> {
  const rows = await readAllPages(async (from, to) => {
    const { data, error } = await sb
      .from("task_loop_topics")
      .select("id,topic_text,source_ref,source_kind,created_at")
      .eq("agent_id", "312")
      .eq("status", "open")
      .neq("source_kind", "seed")
      .order("created_at", { ascending: false })
      .order("id", { ascending: true })
      .range(from, to);
    if (error) throw new Error(error.message);
    return (data || []) as { id: string; topic_text: string; source_ref: string | null }[];
  });
  if (!rows.length) return [];
  type Prop = { topic_id: string; proposal_index: number; label: string; body: string; is_starred: boolean };
  const byTopic = new Map<string, { index: number; label: string; body: string; starred: boolean }[]>();
  // 1回の問い合わせに id を並べすぎない（100 件ずつ）
  for (let i = 0; i < rows.length; i += 100) {
    const ids = rows.slice(i, i + 100).map((r) => r.id);
    const props = await readAllPages(async (from, to) => {
      const { data, error } = await sb
        .from("task_loop_proposals")
        .select("topic_id,proposal_index,label,body,is_starred")
        .in("topic_id", ids)
        .order("topic_id", { ascending: true })
        .order("proposal_index", { ascending: true })
        .range(from, to);
      if (error) throw new Error(error.message);
      return (data || []) as Prop[];
    }, 500);
    for (const p of props) {
      const list = byTopic.get(p.topic_id) || [];
      list.push({ index: p.proposal_index, label: p.label, body: p.body, starred: !!p.is_starred });
      byTopic.set(p.topic_id, list);
    }
  }
  return rows
    .map((r) => {
      const list = (byTopic.get(r.id) || []).sort((a, b) => a.index - b.index);
      return {
        id: r.id,
        dbId: r.id,
        title: titleOf(r.topic_text),
        topicText: r.topic_text,
        sourceRef: r.source_ref || undefined,
        starred: list.find((p) => p.starred)?.index,
        proposals: list.map(({ index, label, body }) => ({ index, label, body })),
      };
    })
    .filter((t) => t.proposals.length > 0);
}

/** 「[Slack #consult 11/2 00:38・依頼] todoistへ追加して。315健全化…」→「315健全化…」（タブ用の短い名前） */
export function titleOf(text: string): string {
  const body = text.replace(/^\[[^\]]*\]\s*/, "").split("\n")[0];
  const t = body.replace(/^(todoist(へ|に)?(追加し|入れ)て(おいて|ください)?[。、,\s]*|起票して[。、,\s]*)/i, "");
  return t.length > 14 ? `${t.slice(0, 14)}…` : t || "お題";
}

import Link from "next/link";
import { randomUUID } from "node:crypto";
import { createClient } from "@/lib/supabase/server";
import { createServiceClient } from "@/lib/supabase/admin";
import { LABELS, validRule } from "@/lib/notificationPolicy";
import { restoreNotification } from "@/app/actions/notificationPolicy";

export const dynamic = "force-dynamic";
type Event = { source: string; category: string; mode: string; example?: string; event_ref?: string };
export default async function NotificationsPage() {
  const db = await createClient();
  const viewer = await db.rpc("send_approval_viewer");
  if (viewer.error || viewer.data !== "owner") return <main className="p-6">本人のログインで開いてください。</main>;
  const since = new Date(Date.now() - 7 * 86400000).toISOString();
  const events: { notification: Event; recorded_at: string }[] = [];
  let unavailable = false;
  for (let start = 0; ; start += 1000) {
    const r = await db.from("report_log").select("notification,recorded_at").eq("kind", "notification")
      .gte("recorded_at", since).order("id", { ascending: false }).range(start, start + 999);
    if (r.error) { unavailable = true; break; }
    events.push(...(r.data || []) as typeof events);
    if ((r.data || []).length < 1000) break;
  }
  const groups = new Map<string, { source: string; category: string; count: number; example: string; at: string }>();
  for (const row of events) {
    const e = row.notification;
    if (!e || !validRule(e.source, e.category, "quiet") || e.mode === "immediate") continue;
    const key = `${e.source}:${e.category}`;
    const prior = groups.get(key);
    if (prior) prior.count++;
    else groups.set(key, { source: e.source, category: e.category, count: 1, example: e.example || e.category, at: row.recorded_at });
  }
  const preferences = new Map<string, string>();
  const svc = createServiceClient();
  if (!svc) unavailable = true;
  else for (let start = 0; ; start += 1000) {
    const r = await svc.from("owner_decisions").select("target_id,action,payload,created_at")
      .eq("surface", "rule_review").eq("target_type", "notification_rule")
      .order("created_at", { ascending: false }).order("id", { ascending: false }).range(start, start + 999);
    if (r.error) { unavailable = true; break; }
    for (const row of r.data || []) {
      if (preferences.has(row.target_id)) continue;
      const [source, category] = String(row.target_id).split(":");
      const mode = row.action === "rule_accept" ? row.payload?.notification_mode : "quiet";
      if (!validRule(source, category, mode)) continue;
      preferences.set(row.target_id, mode);
      if (!groups.has(row.target_id)) groups.set(row.target_id, { source, category, count: 0, example: category, at: row.created_at });
    }
    if ((r.data || []).length < 1000) break;
  }
  return <main className="mx-auto max-w-2xl space-y-5 p-4">
    <Link href="/kpi?b=ask" className="underline">質問の一覧へ</Link>
    <h1 className="text-2xl font-bold">止めた通知</h1>
    <p>期限直前・明示承認・重大な異常は、いつもすぐ知らせます。ここでは変更できません。</p>
    <p>直近7日の記録です。戻すのはこれからの通知だけで、過去分は再送しません。</p>
    {unavailable ? <p role="status">通知の記録を取得できません。更新前または接続を確認できないため、戻すボタンは表示していません。</p>
      : groups.size === 0 ? <p>取得した範囲に止めた通知はありません。端末の通知件数を表す数字ではありません。</p>
      : [...groups.values()].map(g => <section key={`${g.source}:${g.category}`} className="space-y-3 rounded-xl border p-4">
        <h2 className="font-bold">{g.source} · {LABELS[g.category]} <span>{g.count}件</span></h2>
        <p>今の選択：{{ immediate: "すぐ鳴らす", digest: "朝夜のまとめ", quiet: "自分で見る" }[preferences.get(`${g.source}:${g.category}`) || "quiet"]}</p>
        <p className="text-sm">直近の例：{LABELS[g.example] || LABELS[g.category]}（{new Date(g.at).toLocaleString("ja-JP", { timeZone: "Asia/Tokyo" })}）</p>
        <form action={restoreNotification} className="flex flex-wrap gap-2">
          <input type="hidden" name="source" value={g.source}/><input type="hidden" name="kind" value={g.category}/>
          <input type="hidden" name="op" value={randomUUID()}/>
          <button name="mode" value="immediate" className="min-h-12 rounded-lg bg-slate-900 px-4 text-white">戻す · すぐ鳴らす</button>
          <button name="mode" value="digest" className="min-h-12 rounded-lg border px-4">朝夜のまとめへ</button>
          <button name="mode" value="quiet" className="min-h-12 rounded-lg border px-4">自分で見る</button>
        </form>
      </section>)}
  </main>;
}

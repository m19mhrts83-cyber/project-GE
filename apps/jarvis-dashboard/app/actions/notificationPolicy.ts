"use server";

import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { createServiceClient } from "@/lib/supabase/admin";
import { normalizeDecision } from "@/lib/decisionContract";
import { choice, type NotificationKind } from "@/lib/notificationPolicy";

export async function restoreNotification(form: FormData) {
  const db = await createClient();
  const { data: { user } } = await db.auth.getUser();
  if (!user) throw new Error("ログインしてください");
  const viewer = await db.rpc("send_approval_viewer");
  if (viewer.error || viewer.data !== "owner") throw new Error("本人だけが変更できます");
  const svc = createServiceClient();
  if (!svc) throw new Error("記録先を取得できません");
  // Old schema: do not claim restoration is active if the sender cannot record it yet.
  const ready = await db.from("report_log").select("notification").limit(0);
  if (ready.error) throw new Error("通知用の更新がまだ適用されていません");
  const input = choice(String(form.get("source") || ""), String(form.get("kind") || "") as NotificationKind,
    String(form.get("mode") || ""), String(form.get("op") || ""));
  const row = normalizeDecision({ ...input, payload: { ...input.payload, actor: user.id } });
  if (!row.ok) throw new Error(row.error);
  const saved = await svc.from("owner_decisions").insert(row.row);
  if (saved.error && saved.error.code !== "23505") throw new Error("変更を記録できませんでした");
  revalidatePath("/kpi/notifications");
}

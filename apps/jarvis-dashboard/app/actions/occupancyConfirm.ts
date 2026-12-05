"use server";

/**
 * 118 号室入居台帳: 送金明細と記録が食い違った号室の確認ボタン。
 * 待ち一覧 = sync_meta.occupancy_confirm_pending（scripts/jarvis_property_occupancy_monthly.py が作る）
 * 判断ログ = sync_meta.occupancy_decisions（本人の選択と、本人が書いた理由だけ。補作しない）
 */
import { createClient } from "@/lib/supabase/server";
import { parseMemoLog, type UnitMemoEntry } from "@/lib/occupancy";
import { revalidatePath } from "next/cache";

export type OccupancyPending = {
  key: string;
  unit_id: string;
  ym: string;
  reason: string;
  current_status: string;
  suggested: "occupied" | "vacant";
  evidence?: string[];
  run_id?: string;
};

export type OccupancyDecision = {
  decision_id: string;
  key: string;
  unit_id: string;
  ym: string;
  suggested: string;
  choice: "occupied" | "vacant" | "hold";
  reason: string;
  scope: "this_time";
  run_id?: string;
  at: string;
};

type Result = { ok: true } | { ok: false; error: string };

const PENDING_KEY = "occupancy_confirm_pending";
const DECISIONS_KEY = "occupancy_decisions";

function parseList<T>(raw: string | null | undefined): T[] {
  if (!raw) return [];
  try {
    const v = JSON.parse(raw);
    return Array.isArray(v) ? (v as T[]) : [];
  } catch {
    return [];
  }
}

export async function confirmOccupancy(input: {
  key: string;
  choice: "occupied" | "vacant" | "hold";
  reason?: string;
}): Promise<Result> {
  const choice = input.choice;
  if (!["occupied", "vacant", "hold"].includes(choice)) {
    return { ok: false, error: "選択が不正です" };
  }
  const supabase = await createClient();
  const { data: metaRows, error: metaErr } = await supabase
    .from("sync_meta")
    .select("key,value")
    .in("key", [PENDING_KEY, DECISIONS_KEY]);
  if (metaErr) return { ok: false, error: metaErr.message };
  const byKey = new Map((metaRows || []).map((r) => [r.key, r.value]));
  const pending = parseList<OccupancyPending>(byKey.get(PENDING_KEY));
  const item = pending.find((p) => p.key === input.key);
  if (!item) return { ok: false, error: "確認待ちに見つかりません（更新済みの可能性）" };

  const now = new Date().toISOString();
  const reason = String(input.reason || "").trim().slice(0, 200);

  if (choice !== "hold") {
    const { data: row, error } = await supabase
      .from("property_units")
      .select("id,status,payload")
      .eq("id", item.unit_id)
      .maybeSingle();
    if (error) return { ok: false, error: error.message };
    if (!row) return { ok: false, error: "号室が見つかりません" };
    const payload =
      row.payload && typeof row.payload === "object" && !Array.isArray(row.payload)
        ? { ...(row.payload as Record<string, unknown>) }
        : {};
    const log = parseMemoLog(payload.memo_log);
    const label = choice === "vacant" ? "空室" : "入居";
    const entry: UnitMemoEntry = {
      at: now,
      text: `118 確認ボタン ${item.ym}: ${label}${reason ? ` · 理由: ${reason}` : ""}`,
      source: "ui",
    };
    payload.memo_log = [...log, entry].slice(-80);
    const { error: upErr } = await supabase
      .from("property_units")
      .update({ status: choice, payload, updated_at: now })
      .eq("id", item.unit_id);
    if (upErr) return { ok: false, error: upErr.message };
    if (row.status !== choice) {
      await supabase.from("property_occupancy_events").insert({
        occurred_on: `${item.ym}-01`,
        event_type: choice,
        property_id: item.unit_id.replace(/-\d{3}$/, ""),
        room: item.unit_id.slice(-3),
        source: "user_confirm",
        ref: `118 確認ボタン ${item.ym}`,
        note: reason || null,
        payload: { dedupe_key: `${item.unit_id}|${item.ym}|${choice}`, run_id: item.run_id },
      });
    }
  }

  const decisions = parseList<OccupancyDecision>(byKey.get(DECISIONS_KEY));
  decisions.push({
    decision_id: `occ-${Date.now()}`,
    key: item.key,
    unit_id: item.unit_id,
    ym: item.ym,
    suggested: item.suggested,
    choice,
    reason,
    scope: "this_time",
    run_id: item.run_id,
    at: now,
  });
  // 保留は待ちに残さず判断ログだけ（次回の実行で同じ食い違いなら再び出る）
  const nextPending = pending.filter((p) => p.key !== item.key);
  const { error: saveErr } = await supabase.from("sync_meta").upsert([
    { key: PENDING_KEY, value: JSON.stringify(nextPending), updated_at: now },
    { key: DECISIONS_KEY, value: JSON.stringify(decisions.slice(-200)), updated_at: now },
  ]);
  if (saveErr) return { ok: false, error: saveErr.message };

  revalidatePath("/properties");
  revalidatePath("/");
  return { ok: true };
}

"use server";

/**
 * KPI ボード（/kpi）の行のボタン: 済み・あとで・担当に渡す（アイテム592）。
 * 1押し＝受け皿の表 kpi_board_actions に1行。済み・あとでは owner_decisions（surface=kpi_board）にも1行残す。
 * 表への記録と判断の記録は別々に成否を返す（片方だけ成功を「全部成功」と言わない）。
 * 担当に渡すは pending で入れるだけ。拾うのは Orca の定時＋大佐（scripts/jarvis_kpi_board_handoff.py の check・list・mark）。
 * 元の数字・外への送信・削除には触らない。
 */
import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { createServiceClient } from "@/lib/supabase/admin";
import { normalizeDecision } from "@/lib/decisionContract";
import { ACTION_LABEL, DECISION_ACTION, pressRow, type PressInput } from "@/lib/kpiBoardActions";

export type PressResult = { ok: true; duplicate: boolean; logged: boolean | null } | { ok: false; error: string };

export async function pressBoardButton(input: PressInput): Promise<PressResult> {
  const auth = await createClient();
  const {
    data: { user },
  } = await auth.auth.getUser();
  if (!user) return { ok: false, error: "ログインが切れています" };

  const p = pressRow(input, Date.now());
  if (!p.ok) return { ok: false, error: p.error };
  const row = p.row;

  const sb = createServiceClient();
  if (!sb) return { ok: false, error: "Supabase が未設定です" };

  const ins = await sb.from("kpi_board_actions").insert(row);
  const duplicate = ins.error?.code === "23505";
  if (ins.error && !duplicate) return { ok: false, error: `記録できませんでした（${ins.error.message.slice(0, 80)}）` };
  // 渡せなかった行をもう一度押した時は、拾い直してもらう
  if (duplicate && row.action === "handoff") {
    const again = await sb.from("kpi_board_actions").update({ handoff_state: "pending", handoff_tries: 0, handoff_error: null }).eq("idem_key", row.idem_key).eq("handoff_state", "failed");
    if (again.error) return { ok: false, error: `渡し直しを記録できませんでした（${again.error.message.slice(0, 80)}）` };
  }

  let logged: boolean | null = null;
  if (row.action !== "handoff") {
    const n = normalizeDecision({
      surface: "kpi_board",
      action: DECISION_ACTION[row.action],
      source: "dashboard",
      targetType: "kpi_row",
      targetId: row.row_id,
      idemKey: row.idem_key,
      subject: row.title,
      // 本人の言葉＝押したボタンの名前。理由は入れない（補作しない）
      payload: { button: ACTION_LABEL[row.action], value: row.value, hide_until: row.hide_until, source_detail: "dashboard_kpi_board", actor: user.id },
    });
    if (!n.ok) logged = false;
    else {
      const dec = await sb.from("owner_decisions").insert(n.row);
      logged = !dec.error || dec.error.code === "23505";
    }
  }
  revalidatePath("/kpi");
  return { ok: true, duplicate, logged };
}

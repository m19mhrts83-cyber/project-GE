"use server";

/**
 * KPI ボード（/kpi）の行のボタン: 済み・あとで・担当に渡す と、その取り消し（アイテム592）。
 * 1押し＝受け皿の表 kpi_board_actions に1行（操作 ID 付き）。済み・あとでは owner_decisions（surface=kpi_board）にも1行残す。
 * 表への記録と判断の記録は別々に成否を返す（片方だけ成功を「全部成功」と言わない）。
 * 担当に渡すは pending で入れるだけ。拾うのは Orca の定時＋大佐（scripts/jarvis_kpi_board_handoff.py の check・list・mark）。
 * 取り消しは、同じ操作 ID を指して打ち消す行を足す（元の行は消さない）。担当に渡すは、まだ拾われていない時だけ取り消せる。
 * 元の数字・外への送信・削除には触らない。
 */
import { randomUUID } from "node:crypto";
import { revalidatePath } from "next/cache";
import { createClient } from "@/lib/supabase/server";
import { createServiceClient } from "@/lib/supabase/admin";
import { normalizeDecision } from "@/lib/decisionContract";
import { ACTION_LABEL, DECISION_ACTION, isOpId, pressRow, sameDayPress, undoKey, undoRow, type BoardActionRow, type PressInput, type StoredAction } from "@/lib/kpiBoardActions";

/** opId＝取り消しに使える操作 ID（列を足す前の表では null＝取り消せない） */
export type PressResult = { ok: true; duplicate: boolean; logged: boolean | null; opId: string | null } | { ok: false; error: string };
/** logged＝判断の記録（action=undone）にも残せたか */
export type UndoResult = { ok: true; duplicate: boolean; logged: boolean } | { ok: false; error: string };

const TABLE = "kpi_board_actions";
/** 列がまだ無い（SQL を当てる前）時のエラー */
const noColumn = (e: { code?: string; message?: string } | null | undefined) => !!e && (e.code === "42703" || e.code === "PGRST204" || /op_id|undo_of/.test(e.message ?? ""));
const short = (m: string | undefined) => (m ?? "").slice(0, 80);

async function signedIn() {
  const auth = await createClient();
  const {
    data: { user },
  } = await auth.auth.getUser();
  return user;
}

export async function pressBoardButton(input: PressInput): Promise<PressResult> {
  const user = await signedIn();
  if (!user) return { ok: false, error: "ログインが切れています" };

  const now = Date.now();
  const p = pressRow(input, now);
  if (!p.ok) return { ok: false, error: p.error };
  let row: BoardActionRow = p.row;

  const sb = createServiceClient();
  if (!sb) return { ok: false, error: "Supabase が未設定です" };

  let duplicate = false;
  let opId: string | null = row.op_id ?? null;
  let legacy = !opId;
  if (!legacy) {
    // 同じ行・同じボタンを同じ日にもう押してある（取り消していない）なら、行を足さない
    const recent = await sb.from(TABLE).select("row_id,action,created_at,hide_until,handoff_state,handoff_at,op_id,undo_of").eq("row_id", row.row_id).gte("created_at", new Date(now - 2 * 86_400_000).toISOString()).order("created_at", { ascending: true }).limit(200);
    if (recent.error && noColumn(recent.error)) legacy = true;
    else if (recent.error) return { ok: false, error: `保存できていません（${short(recent.error.message)}）` };
    else {
      const before = sameDayPress((recent.data || []) as StoredAction[], row.row_id, row.action, now);
      if (before) {
        duplicate = true;
        opId = before.op_id ?? null;
      } else {
        const ins = await sb.from(TABLE).insert(row);
        // 同じ操作 ID の送り直しは1行のまま
        if (ins.error?.code === "23505") duplicate = true;
        else if (ins.error && noColumn(ins.error)) legacy = true;
        else if (ins.error) return { ok: false, error: `保存できていません（${short(ins.error.message)}）` };
      }
    }
  }
  if (legacy) {
    // 列を足す前の表: 前からの形（行＋ボタン＋日の鍵）で入れる。取り消しはできない
    const old = pressRow({ ...input, opId: null }, now);
    if (!old.ok) return { ok: false, error: old.error };
    row = old.row;
    opId = null;
    const ins = await sb.from(TABLE).insert(row);
    duplicate = ins.error?.code === "23505";
    if (ins.error && !duplicate) return { ok: false, error: `保存できていません（${short(ins.error.message)}）` };
    if (duplicate && row.action === "handoff") {
      const again = await sb.from(TABLE).update({ handoff_state: "pending", handoff_tries: 0, handoff_error: null }).eq("idem_key", row.idem_key).eq("handoff_state", "failed");
      if (again.error) return { ok: false, error: `渡し直しを記録できませんでした（${short(again.error.message)}）` };
    }
  }

  let logged: boolean | null = null;
  if (row.action !== "handoff" && !(duplicate && !legacy)) {
    const n = normalizeDecision({
      surface: "kpi_board",
      action: DECISION_ACTION[row.action],
      source: "dashboard",
      targetType: "kpi_row",
      targetId: row.row_id,
      idemKey: row.idem_key,
      subject: row.title,
      // 本人の言葉＝押したボタンの名前。理由は入れない（補作しない）
      payload: { button: ACTION_LABEL[row.action], value: row.value, hide_until: row.hide_until, source_detail: "dashboard_kpi_board", actor: user.id, ...(opId ? { op_id: opId } : {}) },
    });
    if (!n.ok) logged = false;
    else {
      const dec = await sb.from("owner_decisions").insert(n.row);
      logged = !dec.error || dec.error.code === "23505";
    }
  }
  revalidatePath("/kpi");
  return { ok: true, duplicate, logged, opId };
}

/** 押したボタンを取り消す: 同じ操作 ID を指して打ち消す行を足す。2回送っても1行 */
export async function undoBoardButton(input: { opId: string }): Promise<UndoResult> {
  const user = await signedIn();
  if (!user) return { ok: false, error: "ログインが切れています" };
  if (!isOpId(input?.opId)) return { ok: false, error: "操作 ID が不正です" };
  const sb = createServiceClient();
  if (!sb) return { ok: false, error: "Supabase が未設定です" };

  const got = await sb.from(TABLE).select("row_id,action,title,value,href,handoff_state,op_id").eq("op_id", input.opId).limit(1);
  if (got.error) return { ok: false, error: `取り消せていません（${short(got.error.message)}）` };
  const target = (got.data || [])[0] as { row_id: string; action: string; title: string | null; value: string | null; href: string | null; handoff_state: string | null; op_id: string } | undefined;
  if (!target || target.action === "undo") return { ok: false, error: "取り消す押下が見つかりません" };

  if (target.action === "handoff" && target.handoff_state !== "cancelled") {
    // まだ拾われていない時だけ取り消せる（拾い役は pending だけを見る）
    const stop = await sb.from(TABLE).update({ handoff_state: "cancelled" }).eq("op_id", input.opId).eq("handoff_state", "pending").select("id");
    if (stop.error) return { ok: false, error: `取り消せていません（${short(stop.error.message)}）` };
    if (!(stop.data || []).length) return { ok: false, error: "もう担当に渡っています（取り消せません）" };
  }
  const ins = await sb.from(TABLE).insert(undoRow(target, randomUUID()));
  const duplicate = ins.error?.code === "23505";
  if (ins.error && !duplicate) return { ok: false, error: `取り消せていません（${short(ins.error.message)}）` };
  // 判断の記録にも1行（取り消し）。元の操作 ID を指す。数える側は、元の押下もこの行も数えない
  let logged = false;
  const n = normalizeDecision({
    surface: "kpi_board",
    action: "undone",
    source: "dashboard",
    targetType: "kpi_row",
    targetId: target.row_id,
    idemKey: undoKey(input.opId),
    subject: target.title,
    // 本人の言葉＝押したボタンの名前。理由は入れない（補作しない）
    payload: { button: "取り消す", undo_of: input.opId, undone_button: target.action, source_detail: "dashboard_kpi_board", actor: user.id },
  });
  if (n.ok) {
    const dec = await sb.from("owner_decisions").insert(n.row);
    logged = !dec.error || dec.error.code === "23505";
  }
  revalidatePath("/kpi");
  return { ok: true, duplicate, logged };
}

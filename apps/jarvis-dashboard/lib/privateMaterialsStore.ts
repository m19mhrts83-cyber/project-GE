import { createServiceClient } from "@/lib/supabase/admin";
import { createClient } from "@/lib/supabase/server";
import {
  PRIVATE_MATERIALS_BUCKET,
  manifestKey,
  type MaterialManifest,
} from "@/lib/privateMaterials";

export type ManifestResult =
  | { ok: true; manifest: MaterialManifest }
  | { ok: false; reason: string };

/**
 * ログイン中の人が名簿（private.app_members）に載っているか。
 * 名簿そのものは API から見えないので、名簿の人だけに見える表（sync_meta・RLS は app_is_member）を
 * 本人のログインで1行読めるかで確かめる。読めない・失敗は「載っていない」と同じに扱う。
 */
export async function isMaterialsMember(): Promise<boolean> {
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) return false;
  const { data, error } = await supabase.from("sync_meta").select("key").limit(1);
  return !error && (data?.length ?? 0) > 0;
}

/** 呼ぶ側で isMaterialsMember を確かめてから使う */
export async function loadManifest(year: string): Promise<ManifestResult> {
  const sb = createServiceClient();
  if (!sb) return { ok: false, reason: "Supabase が未設定" };
  const { data, error } = await sb.storage
    .from(PRIVATE_MATERIALS_BUCKET)
    .download(manifestKey(year));
  if (error || !data) return { ok: false, reason: "台帳が見つからないか、読めない" };
  try {
    return { ok: true, manifest: JSON.parse(await data.text()) as MaterialManifest };
  } catch {
    return { ok: false, reason: "台帳の形が壊れている" };
  }
}

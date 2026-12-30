import { createServiceClient } from "@/lib/supabase/admin";
import {
  PRIVATE_MATERIALS_BUCKET,
  manifestKey,
  type MaterialManifest,
} from "@/lib/privateMaterials";

export type ManifestResult =
  | { ok: true; manifest: MaterialManifest }
  | { ok: false; reason: string };

/** 呼ぶ側でログインを確かめてから使う */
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

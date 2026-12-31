import { NextResponse, type NextRequest } from "next/server";
import {
  HTML_HEADERS,
  PRIVATE_MATERIALS_BUCKET,
  SIGNED_URL_SECONDS,
  findMaterial,
  isInlineHtml,
  isYear,
  saveName,
  withSaveName,
} from "@/lib/privateMaterials";
import { isMaterialsMember, loadManifest } from "@/lib/privateMaterialsStore";
import { createServiceClient } from "@/lib/supabase/admin";

/** 非公開の資料を、ログインした名簿の人にだけ開く（アイテム788）。台帳に載っている物しか返さない */
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function text(message: string, status: number) {
  return new NextResponse(message, {
    status,
    headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "private, no-store" },
  });
}

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ year: string; path: string[] }> },
) {
  // middleware でも止めているが、ここでも確かめる
  if (!(await isMaterialsMember())) return text("この資料を開ける人ではありません", 403);

  const { year, path } = await params;
  if (!isYear(year)) return text("見つかりません", 404);
  const loaded = await loadManifest(year);
  if (!loaded.ok) return text(`資料を読めません（${loaded.reason}）`, 502);
  const file = findMaterial(loaded.manifest.files, path);
  if (!file) return text("この資料は台帳にありません", 404);

  const sb = createServiceClient();
  if (!sb) return text("Supabase が未設定です", 502);
  const bucket = sb.storage.from(PRIVATE_MATERIALS_BUCKET);
  if (isInlineHtml(file)) {
    const { data, error } = await bucket.download(file.key);
    if (error || !data) return text("資料の本体を読めません", 502);
    return new NextResponse(await data.arrayBuffer(), { headers: HTML_HEADERS });
  }
  const { data, error } = await bucket.createSignedUrl(file.key, SIGNED_URL_SECONDS);
  if (error || !data) return text("資料の本体を読めません", 502);
  const name = saveName(path, request.nextUrl.searchParams.has("save"));
  return NextResponse.redirect(withSaveName(data.signedUrl, name), {
    status: 302,
    headers: { "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer" },
  });
}
